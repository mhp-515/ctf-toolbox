#include <stdio.h>
#include <string.h>
#include <stdint.h>

int main() {
    volatile int secret = 0;   /* 权限标志：0 = 无权限 */
    char buf[8];               /* 只有 8 字节的输入缓冲区 */

    /* 打印两个变量在栈上的位置 */
    uintptr_t addr_buf    = (uintptr_t)buf;
    uintptr_t addr_secret = (uintptr_t)&secret;
    long delta = (long)addr_secret - (long)addr_buf;

    printf("=== 栈布局（地址越大越靠栈底，溢出往高处写）===\n");
    printf("buf    地址: 0x%lx\n", (unsigned long)addr_buf);
    printf("secret 地址: 0x%lx\n", (unsigned long)addr_secret);
    printf("两者相距: %ld 字节（secret 在 buf 上方）\n", delta);
    printf("=> buf 占 8 字节；从第 %ld 个字符起，就会写进 secret\n\n",
           delta + 1);

    printf("输入你的名字：");
    scanf("%s", buf);          /* 危险：不检查长度，写超了就溢出 */

    printf("你好 %s\n", buf);

    if (secret != 0) {
        printf("\n[!] secret 被改成了 0x%x\n", secret);
        printf("flag{overflow_win}\n");   /* 溢出成功，flag 泄露 */
    } else {
        printf("\nsecret 还是 0，权限不够，没拿到 flag。\n");
    }
    return 0;
}
