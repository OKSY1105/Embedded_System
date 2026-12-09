#include <stdio.h>
#include "uart.h"


int main(void)
{
    uint8_t data;

    uart_init();

    while (1)
    {
        /* Zybo에서 1 byte 수신 */
        data = uart_read();

        /* 받은 데이터를 그대로 Zybo로 Echo */
        uart_write(data);
    }
}