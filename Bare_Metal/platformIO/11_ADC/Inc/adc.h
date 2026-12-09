#ifndef ADC_H_
#define ADC_H_

#include <stdint.h>
#include "stm32f4xx.h"

void pc0_adc_init(void);
void start_conversion(void);
uint32_t adc_read(void);

#endif