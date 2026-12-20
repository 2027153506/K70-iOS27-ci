/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* K70 (vermeer / SM8550) IPC router (QRTR) link to ADSP on GLINK channel "IPCRTR".
 * Extends ShengQrtr.c with wider service listing (256 B), 4 KiB RX ring for large SSC
 * sensor indications (0x0022), and client-port registration/send/lookup helpers for
 * K70SensorProbe (ADSP SSC SEE QMI service 0x190). */
#include <stddef.h>
#include <stdint.h>
#include "QcomQrtr.h"
#include "ShengAdsp.h"

extern int printf(const char *fmt, ...);

volatile int32_t native_qrtr_stats[16];
char native_qrtr_text[256];

enum { kLocalNode = 1, kLocatorPort = 1 };

static const char *const kAudio[] = {"avs/audio", NULL};
static const char *const kGps[] = {"gps/gps_service", NULL};
static const QcomPdDomain kDomains[] = {
    {"msm/adsp/audio_pd", 74, kAudio},   {"msm/adsp/root_pd", 74, NULL}, {"msm/adsp/charger_pd", 74, NULL},
    {"msm/adsp/sensor_pd", 74, NULL},    {"msm/cdsp/root_pd", 76, NULL}, {"msm/modem/root_pd", 180, kGps},
};

static QcomQrtr gQrtr;
static uint32_t epoch;
uint32_t k70_qrtr_epoch(void) {return __atomic_load_n(&epoch,__ATOMIC_ACQUIRE);}
static void advance(void) {__atomic_add_fetch(&epoch,1u,__ATOMIC_ACQ_REL);}

static ShengAdspChannel *gChannel;

static int send_pkt(void *context, const uint8_t *packet, uint32_t length)
{
    (void)context;
    return sheng_adsp_send(gChannel, packet, length) ? -1 : 0;
}

static void hex(char *out, unsigned *at, unsigned cap, uint32_t value)
{
    char digits[8];
    unsigned n = 0;
    do { digits[n++] = "0123456789abcdef"[value & 15]; value >>= 4; } while (value && n < 8);
    while (n && *at + 1 < cap) out[(*at)++] = digits[--n];
}

static void counters(void)
{
    native_qrtr_stats[1] = (int32_t)gQrtr.rx_packets;
    native_qrtr_stats[2] = (int32_t)gQrtr.rx_data;
    native_qrtr_stats[3] = (int32_t)gQrtr.rx_bad;
    native_qrtr_stats[4] = (int32_t)gQrtr.tx_packets;
    native_qrtr_stats[5] = (int32_t)gQrtr.tx_refused;
    native_qrtr_stats[8] = gQrtr.hello_received ? (int32_t)gQrtr.remote_node : -1;
    native_qrtr_stats[9] = (int32_t)gQrtr.remote_count;
    native_qrtr_stats[14]=(int32_t)gQrtr.resumes_sent;
    native_qrtr_stats[12] = (int32_t)gQrtr.rx_unrouted;
    if (gQrtr.hello_received && native_qrtr_stats[0] == 2) native_qrtr_stats[0] = 3;
    unsigned at = 0;
    const unsigned cap = sizeof native_qrtr_text;
    for (uint32_t i = 0; i < gQrtr.remote_count && at + 4 < cap; ++i) {
        if (at) native_qrtr_text[at++] = ' ';
        hex(native_qrtr_text, &at, cap, gQrtr.remote[i].service);
        if (at + 1 < cap) native_qrtr_text[at++] = ':';
        hex(native_qrtr_text, &at, cap, gQrtr.remote[i].instance);
    }
    native_qrtr_text[at] = 0;
}

static void locator(void *context, QcomQrtr *q, uint32_t port, uint32_t node, uint32_t from,
                    const uint8_t *data, uint32_t length)
{
    (void)context;
    uint8_t answer[480];
    QcomQmiMessage m;
    uint32_t size = 0;
    native_qrtr_stats[6]++;
    if (!qcom_qmi_parse(data, length, &m)) {
        const uint8_t *name = qcom_qmi_tlv(&m, 0x01, &size);
        if (name) native_qrtr_stats[13] = (int32_t)(size | (size ? (uint32_t)name[0] << 8 : 0));
    }
    const uint32_t n = qcom_servloc_answer(kDomains, sizeof kDomains / sizeof kDomains[0],
                                           data, length, answer, sizeof answer);
    if (n && !qcom_qrtr_send_data(q, port, node, from, answer, n)) native_qrtr_stats[7]++;
}

static void linkState(void *context, int up)
{
    (void)context;
    if (up) {
        native_qrtr_stats[10]++;
        gQrtr.hello_sent = gQrtr.hello_received = 0;
        gQrtr.remote_count = 0;
        gQrtr.remote_node = QCOM_QRTR_NODE_BROADCAST;
        native_qrtr_stats[0] = 2;
        qcom_qrtr_start(&gQrtr);
    } else {
        gQrtr.remote_count=0;gQrtr.hello_received=0;
        native_qrtr_stats[11]++;
        native_qrtr_stats[0] = 1;
    }
    advance();
    counters();
}

static void linkReceive(void *context, const uint8_t *data, uint32_t length)
{
    (void)context;
    if (!data || length < QCOM_QRTR_HEADER || length>4096) return;
    const uint32_t type=data[4];
    if (!qcom_qrtr_receive(&gQrtr, data, length) &&
        (type==QCOM_QRTR_BYE || type==QCOM_QRTR_HELLO ||
         ((type==QCOM_QRTR_NEW_SERVER || type==QCOM_QRTR_DEL_SERVER) && length>=52 &&
           data[36]==0x90 && data[37]==1 && !data[38] && !data[39]))) advance();
    counters();
}

void sheng_qrtr_start(void)
{
    static const ShengAdspClient client = {linkState, linkReceive};
    qcom_qrtr_init(&gQrtr, kLocalNode, send_pkt, NULL);
    qcom_qrtr_add_service(&gQrtr, QCOM_SERVLOC_SERVICE, QCOM_SERVLOC_INSTANCE, kLocatorPort, locator, NULL);
    /* 4096 B RX intent so QMI_SSC_REPORT_LARGE_IND (0x0022) sensor indications fit intact. */
    gChannel = sheng_adsp_channel("IPCRTR", 4096, 8, 0, &client, NULL);
    native_qrtr_stats[0] = gChannel ? 1 : -1;
}

int k70_qrtr_register_port(uint32_t port, QcomQrtrReceive receive, void *context)
{
    if (!receive || port == QCOM_QRTR_PORT_CTRL) return -1;
    for (uint32_t i = 0; i < gQrtr.local_count; ++i) {
        if (gQrtr.local[i].port == port) {
            return gQrtr.local[i].receive==receive && gQrtr.local[i].context==context?0:-2;
        }
    }
    /* Client-only port: register receive route without announcing a NEW_SERVER. */
    const unsigned i = gQrtr.local_count;
    if(i>=QCOM_QRTR_MAX_LOCAL)return -1;
    gQrtr.local[i].service = 0;
    gQrtr.local[i].instance = 0;
    gQrtr.local[i].port = port;
    gQrtr.local[i].receive = receive;
    gQrtr.local[i].context = context;
    __atomic_store_n(&gQrtr.local_count,i+1,__ATOMIC_RELEASE);
    return 0;
}

int k70_qrtr_find_service(uint32_t service, uint32_t *node_out, uint32_t *port_out, uint32_t *inst_out)
{
    if(!gQrtr.hello_received)return -1;
    const int idx = qcom_qrtr_find_remote(&gQrtr, service);
    if (idx < 0) return -1;
    if (node_out) *node_out = gQrtr.remote[idx].node;
    if (port_out) *port_out = gQrtr.remote[idx].port;
    if (inst_out) *inst_out = gQrtr.remote[idx].instance;
    return 0;
}

int k70_qrtr_send_pkt(uint32_t from_port, uint32_t node, uint32_t port, const uint8_t *data, uint32_t length)
{
    if (!gChannel || !gQrtr.hello_received) return -1;
    const int rc = qcom_qrtr_send_data(&gQrtr, from_port, node, port, data, length);
    counters();
    return rc;
}

void k70_qrtr_dump_all_services(void)
{
    const uint32_t n = gQrtr.remote_count;
    printf("[k70-qrtr-svcs] count=%u node=%u list=\"%s\"\n", n, gQrtr.remote_node, native_qrtr_text);
    for (uint32_t i = 0; i < n && i < QCOM_QRTR_MAX_REMOTE; ++i) {
        printf("[k70-qrtr-svcs]   [%u] svc=0x%x (%u) inst=0x%x node=%u port=%u\n",
               i, gQrtr.remote[i].service, gQrtr.remote[i].service,
               gQrtr.remote[i].instance, gQrtr.remote[i].node, gQrtr.remote[i].port);
    }
}
