/*
 * LP-MSPM0C1104 bare-metal LED blink (register access only).
 *
 * Board pins (TI LaunchPad examples gpio_toggle_output / gpio_software_poll,
 * mspm0-sdk; user's guide SLAU908 table 2-1):
 *   LED1 = PA22 (jumper J7 on; the older E2 board revision uses PA4)
 *   S2   = PA16, pulls the pin to GND, no external resistor -> internal pull-up
 *
 * Behaviour: LED1 blinks every 500 ms; while S2 is held it blinks every 100 ms.
 *
 * Clock: the CPU runs from the internal SYSOSC at 24 MHz after reset (TI
 * example ti_msp_dl_config.h: CPUCLK_FREQ 24000000). The SYSOSC accuracy is a
 * few percent, which does not matter for blinking.
 *
 * Time base: TIMG14 counts BUSCLK (24 MHz) up over 16 bits, so 1 ms = 24,000
 * counts. This chip has no SysTick: on the board (2026-11-10) the SysTick
 * registers read 0 after a write and never count, although the TI header
 * lists SysTick_IRQn. The first version of this program waited on SysTick
 * forever with the LED on.
 */
#include <stdint.h>
#include <ti/devices/msp/m0p/mspm0c110x.h>

#define CPU_HZ        24000000U
#define LED_PIN       (1U << 22)        /* PA22 */
#define BUTTON_PIN    (1U << 16)        /* PA16, S2 */

static void timer_init(void)
{
    /* DriverLib order: clock config, timer mode, clock enable, start. */
    TIMG14->CLKSEL = GPTIMER_CLKSEL_BUSCLK_SEL_ENABLE;
    TIMG14->CLKDIV = GPTIMER_CLKDIV_RATIO_DIV_BY_1;
    TIMG14->COMMONREGS.CPS = 0U;                       /* no prescale */
    TIMG14->COUNTERREGS.LOAD = 0xFFFFU;
    TIMG14->COUNTERREGS.CTRCTL = GPTIMER_CTRCTL_CVAE_ZEROVAL | GPTIMER_CTRCTL_CM_UP |
                                 GPTIMER_CTRCTL_REPEAT_REPEAT_1;   /* free-running up counter */
    TIMG14->COMMONREGS.CCLKCTL = GPTIMER_CCLKCTL_CLKEN_ENABLED;
    TIMG14->COUNTERREGS.CTRCTL |= GPTIMER_CTRCTL_EN_ENABLED;
}

static void delay_ms(uint32_t ms)
{
    while (ms--) {
        uint32_t start = TIMG14->COUNTERREGS.CTR;
        while (((TIMG14->COUNTERREGS.CTR - start) & 0xFFFFU) < CPU_HZ / 1000U) {
        }
    }
}

static void gpio_init(void)
{
    /* Reset GPIOA and TIMG14, then turn their power on (each write needs the KEY field). */
    GPIOA->GPRCM.RSTCTL = GPIO_RSTCTL_KEY_UNLOCK_W | GPIO_RSTCTL_RESETSTKYCLR_CLR |
                          GPIO_RSTCTL_RESETASSERT_ASSERT;
    TIMG14->GPRCM.RSTCTL = GPTIMER_RSTCTL_KEY_UNLOCK_W | GPTIMER_RSTCTL_RESETSTKYCLR_CLR |
                           GPTIMER_RSTCTL_RESETASSERT_ASSERT;
    GPIOA->GPRCM.PWREN = GPIO_PWREN_KEY_UNLOCK_W | GPIO_PWREN_ENABLE_ENABLE;
    TIMG14->GPRCM.PWREN = GPTIMER_PWREN_KEY_UNLOCK_W | GPTIMER_PWREN_ENABLE_ENABLE;
    for (volatile uint32_t i = 0U; i < 16U; i++) {     /* TI: POWER_STARTUP_DELAY 16 */
    }

    /* Pin function 1 = GPIO. PC_CONNECTED connects the pin to the peripheral. */
    IOMUX->SECCFG.PINCM[IOMUX_PINCM23] = IOMUX_PINCM_PC_CONNECTED | 0x00000001U;      /* PA22 out */
    IOMUX->SECCFG.PINCM[IOMUX_PINCM17] = IOMUX_PINCM_INENA_ENABLE | IOMUX_PINCM_PIPU_ENABLE |
                                         IOMUX_PINCM_PC_CONNECTED | 0x00000001U;      /* PA16 in, pull-up */

    GPIOA->DOUTCLR31_0 = LED_PIN;   /* start with the LED off */
    GPIOA->DOESET31_0 = LED_PIN;    /* enable the output driver */
}

int main(void)
{
    gpio_init();
    timer_init();
    for (;;) {
        GPIOA->DOUTTGL31_0 = LED_PIN;
        int pressed = (GPIOA->DIN31_0 & BUTTON_PIN) == 0U;   /* S2 pulls PA16 low */
        delay_ms(pressed ? 100U : 500U);
    }
}
