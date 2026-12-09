#include <stdio.h>
#include "adc.h"
#include "uart.h"

int sensor_value;

int main(void)
{
    uart_init();

    pc0_adc_init();

    start_conversion();

    while (1){
        sensor_value = adc_read();

        printf("Sensor Value : %d \r\n",sensor_value);
    }
}