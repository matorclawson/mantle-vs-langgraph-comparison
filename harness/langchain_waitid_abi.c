/* Target-SDK ABI diagnostic only; not evidence of process containment. */
#include <stddef.h>
#include <signal.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <stdio.h>

_Static_assert(sizeof(siginfo_t) == 104, "siginfo_t size differs from ctypes");
_Static_assert(offsetof(siginfo_t, si_signo) == 0, "si_signo offset differs");
_Static_assert(offsetof(siginfo_t, si_code) == 8, "si_code offset differs");
_Static_assert(offsetof(siginfo_t, si_pid) == 12, "si_pid offset differs");
_Static_assert(offsetof(siginfo_t, si_status) == 20, "si_status offset differs");
_Static_assert(sizeof(id_t) == 4, "id_t differs from ctypes");
_Static_assert(sizeof(idtype_t) == 4, "idtype_t differs from ctypes");
_Static_assert(P_PID == 1, "P_PID differs from diagnostic");
_Static_assert(CLD_KILLED == 2, "CLD_KILLED differs from diagnostic");
_Static_assert(CLD_EXITED == 1, "CLD_EXITED differs from diagnostic");
_Static_assert(WNOHANG == 1 && WEXITED == 4 && WNOWAIT == 32,
               "waitid flags differ from diagnostic");

int main(void) {
    printf("SDK siginfo_t=%zu pid_offset=%zu status_offset=%zu id_t=%zu idtype_t=%zu P_PID=%d flags=%d\n",
           sizeof(siginfo_t), offsetof(siginfo_t, si_pid),
           offsetof(siginfo_t, si_status), sizeof(id_t), sizeof(idtype_t),
           P_PID, WNOHANG | WEXITED | WNOWAIT);
    return 0;
}
