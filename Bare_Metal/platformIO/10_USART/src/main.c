#include <stdio.h>
#include "uart.h"


int main(void){
    uart_init(); 
    while(1)
    {
        printf("Hello frem stm32..... \r\n");
    }
}