// SPDX-License-Identifier: BSD-3-Clause
// Used only by the Mac test. Decode the actual pixels sent through the
// graphics protocol, including the status at each injected failure.
#include <png.h>
static unsigned char rgb[3200][1440][3];
static unsigned last_stage,successful_checkpoints,error_panels;
static unsigned seen_errors[10];
static int final_draw;
static unsigned sample_digit(unsigned x,unsigned y,unsigned size) {
    const unsigned char digits[16][7]={{14,17,19,21,25,17,14},{4,12,4,4,4,4,14},
        {14,17,1,2,4,8,31},{30,1,1,14,1,1,30},{2,6,10,18,31,2,2},{31,16,16,30,1,1,30},
        {6,8,16,30,17,17,14},{31,1,2,4,8,8,8},{14,17,17,14,17,17,14},{14,17,17,15,1,2,12},
        {14,17,17,31,17,17,17},{30,17,17,30,17,17,30},{14,17,16,16,16,17,14},
        {30,17,17,17,17,17,30},{31,16,16,30,16,16,31},{31,16,16,30,16,16,16}};
    unsigned char mask[7]={0};
    for(unsigned i=0;i<7;i++)for(unsigned j=0;j<5;j++)
        mask[i]=(mask[i]<<1)|(rgb[y+size*i+size/2][x+size*j+size/2][0]>128);
    for(unsigned n=0;n<16;n++)if(!memcmp(mask,digits[n],7))return n;
    abort();
}
static void capture_frame(const char *name) {
    png_image image;
    memset(&image,0,sizeof(image));
    image.version=PNG_IMAGE_VERSION;image.width=1440;image.height=3200;
    image.format=PNG_FORMAT_RGB;
    assert(png_image_write_to_file(&image,name,0,rgb,0,NULL));
    png_image_free(&image);
}
static EFI_STATUS EFIAPI host_fill(EFI_GRAPHICS_OUTPUT_PROTOCOL *g, EFI_GRAPHICS_OUTPUT_BLT_PIXEL *px,
        EFI_GRAPHICS_OUTPUT_BLT_OPERATION op, UINTN sx,UINTN sy,UINTN x,UINTN y,UINTN w,UINTN h,UINTN stride) {
    assert(!exits && !successful && g==&display && op==EfiBltVideoFill && !sx && !sy && !stride && px);
    assert(x<1440 && y<3200 && w && h && w<=1440-x && h<=3200-y);
    for(UINTN i=y;i<y+h;i++){
        for(UINTN j=x;j<x+w;j++){
            rgb[i][j][0]=px->Red;rgb[i][j][1]=px->Green;rgb[i][j][2]=px->Blue;
        }
    }
    return EFI_SUCCESS;
}
static EFI_STATUS EFIAPI host_stall(UINTN microseconds) {
    assert(!exits && !successful);
    unsigned leading=sample_digit(280,1280,80);
    unsigned stage=sample_digit(760,1280,80);
    assert(!leading && stage && stage<=9);
    if(microseconds==9000000){
        assert(last_stage==stage && rgb[0][0][0]==0x3b);
        unsigned expected=!expose?1:(exception_level!=4?3:(wrong_gop?7:(simulated_size==SIZE_256MB?8:0)));
        if(!expected){
            unsigned failed=fail_open!=99?fail_open:corrupt;
            assert(failed<4);
            expected=(unsigned[]){4,5,6,6}[failed];
        }
        assert(stage==expected && sample_digit(360,2080,40)==14);
        unsigned status=sample_digit(640,2080,40)*16+sample_digit(880,2080,40);
        assert(status!=0);
        if(stage==8){assert(status==9);capture_frame("host-error-08.png");}
        if(stage==1||stage==3)assert(status==3);
        seen_errors[stage]++;error_panels++;last_stage=0;
        printf("FAILURE HANDLED %02u E%02X\n",stage,status);
    } else {
        assert(stage==last_stage+1 && rgb[0][0][0]==8);
        assert(microseconds==(stage==9?5000000:650000));
        for(unsigned i=0;i<9;i++)assert((rgb[2180][220+120*i][0]>64)==(i<stage));
        last_stage=stage;successful_checkpoints++;
        if(stage==4 && !final_draw)capture_frame("host-read-04.png");
        if(stage==9){capture_frame("host-ready-09.png");final_draw=1;}
    }
    return EFI_SUCCESS;
}
static void start_trace(void) {
    assert(!K70Paint(NULL,1,0));
    assert(!K70Paint(&display,1,0));
    display.Blt=host_fill;
    services.Stall=host_stall;
    assert(!K70Paint(&display,0,0) && !K70Paint(&display,10,0));
    panel.HorizontalResolution=0;
    assert(!K70Paint(&display,1,0));
    panel.HorizontalResolution=1440;
}
static void finish_trace(void) {
    assert(final_draw && last_stage==9 && error_panels==12 && seen_errors[1]==1 && seen_errors[3]==1);
    assert(seen_errors[4]==2 && seen_errors[5]==2 && seen_errors[6]==4 && seen_errors[7]==1 && seen_errors[8]==1);
    printf("PASS virtual GOP 1440x3200, %u progress frames, 12 decoded error panels, all nine stages\n",successful_checkpoints);
}
