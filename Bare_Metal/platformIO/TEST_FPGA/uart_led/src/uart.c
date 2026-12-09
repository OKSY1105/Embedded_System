#include <stdint.h>
#include "uart.h"


/* =========================================================
 * RCC
 * ========================================================= */

/* GPIOG clock enable : RCC_AHB1ENR bit 6 */
#define GPIOGEN       (1U << 6)

/* USART6 clock enable : RCC_APB2ENR bit 5 */
#define USART6EN      (1U << 5)


/* =========================================================
 * UART Configuration
 * ========================================================= */

#define UART_BAUDRATE 115200U

#define SYS_FREQ      16000000U
#define APB2_CLK      SYS_FREQ


/* =========================================================
 * USART CR1
 * ========================================================= */

/* Receiver Enable */
#define CR1_RE        (1U << 2)

/* Transmitter Enable */
#define CR1_TE        (1U << 3)

/*
 * Parity Control Enable
 */
#define CR1_PCE       (1U << 10)

/*
 * Word Length
 *
 * M = 1
 * PCE = 1
 *
 * → 실제 데이터 8bit + parity 1bit
 */
#define CR1_M         (1U << 12)

/* USART Enable */
#define CR1_UE        (1U << 13)


/* =========================================================
 * USART Status Register
 * ========================================================= */

/* RX Data Register Not Empty */
#define SR_RXNE       (1U << 5)

/* TX Data Register Empty */
#define SR_TXE        (1U << 7)


/* =========================================================
 * Function Prototype
 * ========================================================= */

static uint16_t compute_uart_bd(uint32_t periph_clk,
                                uint32_t baudrate);

static void uart_set_baudrate(uint32_t periph_clk,
                              uint32_t baudrate);


/* =========================================================
 * printf redirect
 * ========================================================= */

int __io_putchar(int ch)
{
    uart_write(ch);

    return ch;
}


int _write(int file, char *buf, int len)
{
    (void)file;

    for (int i = 0; i < len; i++)
    {
        uart_write((unsigned char)buf[i]);
    }

    return len;
}


/* =========================================================
 * USART6 Init
 *
 * PG14 = USART6_TX = D1
 * PG9  = USART6_RX = D0
 *
 * 115200
 * 8 Data
 * Even Parity
 * 1 Stop
 * ========================================================= */

void uart_init(void)
{
    /* -----------------------------------------------------
     * 1. GPIOG Clock Enable
     * ----------------------------------------------------- */

    RCC->AHB1ENR |= GPIOGEN;


    /* -----------------------------------------------------
     * 2. PG14 / PG9
     *    Alternate Function Mode = 10
     * ----------------------------------------------------- */

    /* PG14 */
    GPIOG->MODER &= ~(3U << 28);
    GPIOG->MODER |=  (2U << 28);

    /* PG9 */
    GPIOG->MODER &= ~(3U << 18);
    GPIOG->MODER |=  (2U << 18);


    /* -----------------------------------------------------
     * 3. Alternate Function = AF8
     *
     * PG9  → AFR[1] bit [7:4]
     * PG14 → AFR[1] bit [27:24]
     * ----------------------------------------------------- */

    /* PG9 = AF8 */
    GPIOG->AFR[1] &= ~(0xFU << 4);
    GPIOG->AFR[1] |=  (8U << 4);

    /* PG14 = AF8 */
    GPIOG->AFR[1] &= ~(0xFU << 24);
    GPIOG->AFR[1] |=  (8U << 24);


    /* -----------------------------------------------------
     * 4. USART6 Clock Enable
     *
     * USART6는 APB2에 연결되어 있음
     * ----------------------------------------------------- */

    RCC->APB2ENR |= USART6EN;


    /* -----------------------------------------------------
     * 5. USART6를 끈 상태에서 설정
     * ----------------------------------------------------- */

    USART6->CR1 = 0U;
    USART6->CR2 = 0U;
    USART6->CR3 = 0U;


    /* -----------------------------------------------------
     * 6. Baud Rate = 115200
     * ----------------------------------------------------- */

    uart_set_baudrate(APB2_CLK,
                      UART_BAUDRATE);


    /* -----------------------------------------------------
     * 7. UART Frame
     *
     * M   = 1 : 9-bit word
     * PCE = 1 : parity enable
     * PS  = 0 : even parity
     *
     * 결과:
     *
     * 8 Data + Even Parity
     *
     * CR2 STOP = 00이므로 1 Stop Bit
     * ----------------------------------------------------- */

    USART6->CR1 |= CR1_M;
    USART6->CR1 |= CR1_PCE;


    /* -----------------------------------------------------
     * 8. TX / RX Enable
     * ----------------------------------------------------- */

    USART6->CR1 |= CR1_TE;
    USART6->CR1 |= CR1_RE;


    /* -----------------------------------------------------
     * 9. USART Enable
     * ----------------------------------------------------- */

    USART6->CR1 |= CR1_UE;
}


/* =========================================================
 * UART Transmit
 * ========================================================= */

void uart_write(int ch)
{
    /*
     * TXE = 1
     * 송신 데이터 레지스터가 빌 때까지 기다림
     */

    while (!(USART6->SR & SR_TXE))
    {
    }


    /*
     * 8-bit Data 전송
     */

    USART6->DR = (ch & 0xFFU);
}


/* =========================================================
 * UART Receive
 * ========================================================= */

uint8_t uart_read(void)
{
    /*
     * RXNE = 1
     * 데이터가 들어올 때까지 기다림
     */

    while (!(USART6->SR & SR_RXNE))
    {
    }


    /*
     * DR 읽기
     */

    return (uint8_t)(USART6->DR & 0xFFU);
}


/* =========================================================
 * Baud Rate Calculation
 * ========================================================= */

static uint16_t compute_uart_bd(uint32_t periph_clk,
                                uint32_t baudrate)
{
    return (uint16_t)
           ((periph_clk + (baudrate / 2U))
            / baudrate);
}


static void uart_set_baudrate(uint32_t periph_clk,
                              uint32_t baudrate)
{
    USART6->BRR =
        compute_uart_bd(periph_clk,
                        baudrate);
}