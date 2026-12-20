"""Extra context for existing fatal data aborts in a private, timed XNU.
No exception recovery, no pointer dumps or changes to the protection policy.
"""
from pathlib import Path
import hashlib,difflib

SLEH='b22431395eff7ffb05d723297e1da8737a9f24b89d050781cb4e9b9a6c14daa8'
def diagnostic(path:Path):
    rel='osfmk/arm64/sleh.c'
    buf=(path/rel).read_bytes()
    if hashlib.sha256(buf).hexdigest()!=SLEH:raise ValueError('unreviewed synchronous handler')
    old=buf.decode()
    before='#pragma unused (state, esr, far)\n\tpanic_plain("Unhandled implementation specific error\\n");'
    after=r'''#if DEVELOPMENT || DEBUG
	if (ESR_EC(esr) == ESR_EC_DABORT_EL1 && state != NULL && is_saved_state64(state)) {
		extern volatile uint32_t k70_ife_last_op;
		/* A phase/offset and page offsets only. No user data or physical addresses. */
		panic_plain("Unhandled implementation specific error k70op=%x iss=%x pc_lo=%x off=%x\n",
		    k70_ife_last_op, (unsigned)ESR_ISS(esr),
		    (unsigned)(get_saved_state_pc(state) & 0xffff), (unsigned)(far & 0xfff));
	}
#else
#pragma unused (state, esr, far)
#endif
	panic_plain("Unhandled implementation specific error\n");'''
    if old.count(before)!=1:raise ValueError('fatal handler drift')
    result=old.replace(before,after)
    return ''.join(difflib.unified_diff(old.splitlines(True),result.splitlines(True),'a/'+rel,'b/'+rel))
