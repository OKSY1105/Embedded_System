#include "adc.h"

#define GPIOCEN         (1U<<2)
#define ADC1EN          (1U<<8)
#define ADC_CH10        ((1U << 3) | (1U << 1))     // 숫자 10을 정의할 뿐
#define ADC_SEQ_LEN_1   0x00
#define CR2_ADCON       (1U<<0)
#define CR2_CONT        (1u<<1)
#define CR2_SWSTART     (1U<<30)
#define SR_EOC          (1U<<1)

void pc0_adc_init(void) // PC1을 ADC로 설정하고 ADC를 동작 시킨다.
{
    RCC->AHB1ENR |= GPIOCEN;  //GPIOCEN 비트를 1로 해서 GPIOA로 가는 클록 공급을 허용
    
    GPIOC->MODER |= (1U << 0);
    GPIOC->MODER |= (1U << 1);  //GPIOA pin1을 사용하는데 아날로그 모드로 사용.
    
    RCC->APB2ENR |=ADC1EN;
    
    ADC1->SQR3   = ADC_CH10;  // SQR3가 가지고 있는 SQ1칸[4:0] 비트 중에 0번 칸에 1을 넣어 준다. => SQ1(첫번째로 동작한다), [4:0] 비트 중에 0번 칸에 1을 넣는다(채널 1)
    ADC1->SQR1   = ADC_SEQ_LEN_1; // 1번만 확인한다.
    
    ADC1->CR2    = CR2_ADCON; // ADC on
    
}

void start_conversion(void) // 1)센서의 값이 변화면 바로 변경된 값을 반영한다. 
                            // 2)별도의 우선 순위 없이  SQR이 지정한 순서대로 ADC의 측정을 시작한다.
{
    ADC1->CR2 |= CR2_CONT;
    ADC1->CR2 |= CR2_SWSTART;
}

uint32_t adc_read(void)
{
    while(!(ADC1->SR & SR_EOC)) {};     //  ADC1의 상태를 알려주는데 그 중에서 EOC의 상태를 알려준다
    return (ADC1->DR);                  //ADC1이 변화한 결과 숫자가 저장된 곳
}