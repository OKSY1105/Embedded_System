/*
 * LP-MSPM0C1104: operation selector and sender for the 8bit SoC calculator
 * (register access only, no TI DriverLib).
 *
 * The PC page (pc/mspm0_calc_ui.py) only writes the numbers: it sends a
 * number line "A,B" over the XDS110 backchannel UART (UART0, PA27 TX / PA26
 * RX, 115200 8N1) and the board keeps it. Everything else is done with S2:
 *   one press              next operation, ADD -> SUB -> MUL -> DIV -> POW -> GCD -> SQR -> ADD
 *                          (starts at ADD). It takes effect 1 s after the
 *                          press, when no second press came.
 *   two presses within 1 s send: "A,B" CR LF and the current operation line
 *                          CR LF go to the FPGA through a software UART on
 *                          PA24 (J1 pin 5 -> Zybo Pmod JC pin 2), 115200 8E1
 *                          (8bit SoC 02_design/calculator.md).
 *   held 1 s or longer     check: only the current operation line goes to
 *                          the FPGA. The FPGA answers ERR NOARG when its A,B
 *                          are gone (BTN0 reset), else the result with the
 *                          A,B it keeps. This is how the page shows a reset
 *                          of the FPGA, which sends nothing by itself.
 * The FPGA reply goes to the STM32 and its LCD; this board does not read it.
 *
 * Lines from the PC: "A,B" (keep), "?" (report), "!" (send now, same as two
 * presses), "@" (check now, same as a long press); "!" and "@" are for test
 * scripts, the page does not use them.
 * Lines to the PC (CR LF):
 *   MSPM0_CALC ready OP ADD    at start (also after S1 reset: numbers gone)
 *   OP <op>                    after the operation changed, and for "?"
 *   NUM <A,B> | NUM none       after a number line, and for "?"
 *   SENT <A,B> <op>            after both lines went to the FPGA
 *   PROBE <op>                 after the operation line alone went to the FPGA
 *   ERR NONUM                  two presses before any number line
 *   ERR LINE <why>             a PC line that was not kept (format, long, rx)
 * LED1 lights 60 ms when the operation changes and 300 ms when it sends.
 *
 * Board pins (TI SDK examples for LP_MSPM0C1104, user's guide SLAU908B 4.1):
 *   LED1 = PA22 (J7), S2 = PA16 (pulls to GND, internal pull-up),
 *   S1 = reset (NRST) - not usable as an input.
 * S2 is also drawn next to BSL_INVOKE in the schematic: do not hold it while
 * the board powers up or resets.
 *
 * Clock: CPU and bus at 24 MHz from SYSOSC after reset (TI example
 * configuration CPUCLK_FREQ 24000000; the UART clock is BUSCLK). SYSOSC
 * accuracy is -2 % .. +1.2 %; a UART receiver allows about 4 %.
 *
 * Time base: TIMG14 counts BUSCLK up over 16 bits (wraps every 2.73 ms), so
 * time_update() runs in every wait loop. This chip has no SysTick: on the
 * board (2026-11-10) its registers read 0 after a write and never count.
 */
#include <stdint.h>
#include <ti/devices/msp/m0p/mspm0c110x.h>

#define CPU_HZ        24000000U
#define LED_PIN       (1U << 22)        /* PA22, LED1 */
#define BUTTON_PIN    (1U << 16)        /* PA16, S2 */
#define FPGA_TX_PIN   (1U << 24)        /* PA24, J1 pin 5 */

#define PC_BAUD       115200U
/* DriverLib DL_UART_configBaudRate, 16x oversampling: 64 * clock / (16 * baud), rounded.
 * 24 MHz, 115200 -> 833 = IBRD 13, FBRD 1 (115,163 bps, -0.03 %). */
#define PC_BRD_X64    ((CPU_HZ * 8U / PC_BAUD + 1U) / 2U)

#define FPGA_BAUD     115200U
#define BIT_X3        (3U * CPU_HZ / FPGA_BAUD)   /* 625 CPU clocks per 3 bits (208.33 per bit) */

#define LINE_MAX      15U               /* calculator line limit without CR LF */
#define REPLY_GAP_MS  5U                /* after an operation line, wait before the next line */
#define DEBOUNCE_MS   20U
#define DOUBLE_MS     1000U             /* second press within this time = send */
#define LONG_MS       1000U             /* held this long = check (operation line only) */
#define LED_OP_MS     60U
#define LED_SEND_MS   300U

static const char *const OPS[] = { "ADD", "SUB", "MUL", "DIV", "POW", "GCD", "SQR" };
#define OP_COUNT (sizeof OPS / sizeof OPS[0])

/* ---- time: TIMG14 counts BUSCLK up freely over 16 bits ---- */

#define TICK_MASK     0xFFFFU

static uint32_t tick_last;
static uint32_t tick_frac;
static uint32_t ms_now;

static void time_init(void)
{
    /* DriverLib order: clock config, timer mode, clock enable, start. */
    TIMG14->CLKSEL = GPTIMER_CLKSEL_BUSCLK_SEL_ENABLE;
    TIMG14->CLKDIV = GPTIMER_CLKDIV_RATIO_DIV_BY_1;
    TIMG14->COMMONREGS.CPS = 0U;                       /* no prescale */
    TIMG14->COUNTERREGS.LOAD = TICK_MASK;
    TIMG14->COUNTERREGS.CTRCTL = GPTIMER_CTRCTL_CVAE_ZEROVAL | GPTIMER_CTRCTL_CM_UP |
                                 GPTIMER_CTRCTL_REPEAT_REPEAT_1;   /* free-running up counter */
    TIMG14->COMMONREGS.CCLKCTL = GPTIMER_CCLKCTL_CLKEN_ENABLED;
    TIMG14->COUNTERREGS.CTRCTL |= GPTIMER_CTRCTL_EN_ENABLED;
    tick_last = TIMG14->COUNTERREGS.CTR;
}

static uint32_t ticks(void)
{
    return TIMG14->COUNTERREGS.CTR;
}

static uint32_t cycles_since(uint32_t start)      /* valid below 2^16 clocks (2.73 ms) */
{
    return (ticks() - start) & TICK_MASK;
}

static void time_update(void)                     /* call at least every 2.73 ms */
{
    uint32_t now = ticks();
    tick_frac += (now - tick_last) & TICK_MASK;
    tick_last = now;
    while (tick_frac >= CPU_HZ / 1000U) {
        tick_frac -= CPU_HZ / 1000U;
        ms_now++;
    }
}

/* ---- power, pins, PC UART ---- */

static void power_init(void)
{
    /* Same order as the TI generated SYSCFG_DL_initPower: reset, power on, wait. */
    GPIOA->GPRCM.RSTCTL = GPIO_RSTCTL_KEY_UNLOCK_W | GPIO_RSTCTL_RESETSTKYCLR_CLR |
                          GPIO_RSTCTL_RESETASSERT_ASSERT;
    UART0->GPRCM.RSTCTL = UART_RSTCTL_KEY_UNLOCK_W | UART_RSTCTL_RESETSTKYCLR_CLR |
                          UART_RSTCTL_RESETASSERT_ASSERT;
    TIMG14->GPRCM.RSTCTL = GPTIMER_RSTCTL_KEY_UNLOCK_W | GPTIMER_RSTCTL_RESETSTKYCLR_CLR |
                           GPTIMER_RSTCTL_RESETASSERT_ASSERT;
    GPIOA->GPRCM.PWREN = GPIO_PWREN_KEY_UNLOCK_W | GPIO_PWREN_ENABLE_ENABLE;
    UART0->GPRCM.PWREN = UART_PWREN_KEY_UNLOCK_W | UART_PWREN_ENABLE_ENABLE;
    TIMG14->GPRCM.PWREN = GPTIMER_PWREN_KEY_UNLOCK_W | GPTIMER_PWREN_ENABLE_ENABLE;
    for (volatile uint32_t i = 0U; i < 16U; i++) {     /* TI: POWER_STARTUP_DELAY 16 */
    }
}

static void pins_init(void)
{
    IOMUX->SECCFG.PINCM[IOMUX_PINCM23] = IOMUX_PINCM_PC_CONNECTED | IOMUX_PINCM23_PF_GPIOA_DIO22;  /* LED */
    IOMUX->SECCFG.PINCM[IOMUX_PINCM17] = IOMUX_PINCM_INENA_ENABLE | IOMUX_PINCM_PIPU_ENABLE |
                                         IOMUX_PINCM_PC_CONNECTED | IOMUX_PINCM17_PF_GPIOA_DIO16;  /* S2 */
    IOMUX->SECCFG.PINCM[IOMUX_PINCM25] = IOMUX_PINCM_PC_CONNECTED | IOMUX_PINCM25_PF_GPIOA_DIO24;  /* FPGA TX */
    IOMUX->SECCFG.PINCM[IOMUX_PINCM28] = IOMUX_PINCM_PC_CONNECTED | IOMUX_PINCM28_PF_UART0_TX;     /* PA27 */
    IOMUX->SECCFG.PINCM[IOMUX_PINCM27] = IOMUX_PINCM_INENA_ENABLE | IOMUX_PINCM_PC_CONNECTED |
                                         IOMUX_PINCM27_PF_UART0_RX;                                /* PA26 */

    GPIOA->DOUTCLR31_0 = LED_PIN;
    GPIOA->DOUTSET31_0 = FPGA_TX_PIN;              /* UART idle level before the driver turns on */
    GPIOA->DOESET31_0 = LED_PIN | FPGA_TX_PIN;
}

static void pc_uart_init(void)
{
    /* Order of DL_UART_setClockConfig, DL_UART_init, DL_UART_configBaudRate,
     * DL_UART_enableFIFOs and DL_UART_enable (TI mspm0-sdk dl_uart.c / dl_uart.h). */
    UART0->CLKSEL = UART_CLKSEL_BUSCLK_SEL_ENABLE;
    UART0->CLKDIV = UART_CLKDIV_RATIO_DIV_BY_1;
    UART0->CTL0 &= ~UART_CTL0_ENABLE_MASK;
    UART0->CTL0 = UART_CTL0_MODE_UART | UART_CTL0_RXE_ENABLE | UART_CTL0_TXE_ENABLE |
                  UART_CTL0_HSE_OVS16;                               /* no flow control */
    UART0->LCRH = UART_LCRH_WLEN_DATABIT8 | UART_LCRH_PEN_DISABLE;    /* 8N1 */
    UART0->IBRD = PC_BRD_X64 >> 6;
    UART0->FBRD = PC_BRD_X64 & 0x3FU;
    UART0->LCRH = UART0->LCRH;          /* an LCRH write makes the new divisors take effect */
    UART0->CTL0 |= UART_CTL0_FEN_ENABLE;
    UART0->CTL0 |= UART_CTL0_ENABLE_ENABLE;
}

static void pc_putc(char c)
{
    while (UART0->STAT & UART_STAT_TXFF_MASK) {
        time_update();
    }
    UART0->TXDATA = (uint8_t)c;
}

static void pc_puts(const char *s)
{
    while (*s) {
        pc_putc(*s++);
    }
}

static void pc_report_op(uint32_t op)
{
    pc_puts("OP ");
    pc_puts(OPS[op]);
    pc_puts("\r\n");
}

/* ---- FPGA software UART: 115200 bps, 8 data bits, even parity, 1 stop bit ---- */

/* End of bit k (start bit = 0 .. stop bit = 10) in CPU clocks from the frame
 * start: (k + 1) * 208.33, rounded down. The table is built by the compiler,
 * so the bit loop has no division (the Cortex-M0+ has no divide instruction). */
#define EDGE(k)  ((uint16_t)(((k) + 1U) * BIT_X3 / 3U))
static const uint16_t BIT_END[11] = {
    EDGE(0U), EDGE(1U), EDGE(2U), EDGE(3U), EDGE(4U), EDGE(5U),
    EDGE(6U), EDGE(7U), EDGE(8U), EDGE(9U), EDGE(10U)
};

static void fpga_putc(uint8_t b)
{
    uint32_t p = b;
    p ^= p >> 4;
    p ^= p >> 2;
    p ^= p >> 1;
    p &= 1U;                    /* even parity bit: 1 when b has an odd number of ones */
    uint32_t frame = (1U << 10) | (p << 9) | ((uint32_t)b << 1);   /* bit 0 = start bit 0 */

    /* Each bit edge is placed from the frame start, so the rounding does not
     * add up over the frame. No interrupts are enabled. */
    uint32_t start = ticks();
    for (uint32_t k = 0U; k < 11U; k++) {
        if (frame & (1U << k)) {
            GPIOA->DOUTSET31_0 = FPGA_TX_PIN;
        } else {
            GPIOA->DOUTCLR31_0 = FPGA_TX_PIN;
        }
        while (cycles_since(start) < BIT_END[k]) {
        }
    }
}

static void fpga_puts_crlf(const char *s)
{
    while (*s) {
        fpga_putc((uint8_t)*s++);
        time_update();          /* one frame is 95 us; keep the ms clock within its 2.73 ms range */
    }
    fpga_putc('\r');
    fpga_putc('\n');
}

/* ---- PC lines ---- */

/* "-?d{1,3},-?d{1,3}" (the range -128..127 is checked by the FPGA, and by the page) */
static int is_number_line(const char *s)
{
    for (int part = 0; part < 2; part++) {
        if (*s == '-') {
            s++;
        }
        int n = 0;
        while (*s >= '0' && *s <= '9') {
            s++;
            n++;
        }
        if (n < 1 || n > 3) {
            return 0;
        }
        if (part == 0) {
            if (*s != ',') {
                return 0;
            }
            s++;
        }
    }
    return *s == '\0';
}

static uint32_t op_index;
static char numbers[LINE_MAX + 1U];     /* last number line from the PC, "" = none yet */
static uint32_t last_op_ms;
static int sent_once;
static uint32_t led_off_ms;
static int led_on;

static void led_flash(uint32_t ms)
{
    GPIOA->DOUTSET31_0 = LED_PIN;
    led_on = 1;
    led_off_ms = ms_now + ms;
}

static void pc_report_numbers(void)
{
    pc_puts("NUM ");
    pc_puts(numbers[0] ? numbers : "none");
    pc_puts("\r\n");
}

/* Two S2 presses (or "!" from the PC): the kept numbers and the current
 * operation go to the FPGA. */
static void send_to_fpga(void)
{
    if (!numbers[0]) {
        pc_puts("ERR NONUM\r\n");
        return;
    }
    /* calculator.md 2: after an operation line, let the reply go out first */
    while (sent_once && ms_now - last_op_ms < REPLY_GAP_MS) {
        time_update();
    }
    uint32_t op = op_index;
    fpga_puts_crlf(numbers);
    fpga_puts_crlf(OPS[op]);
    time_update();
    last_op_ms = ms_now;
    sent_once = 1;
    led_flash(LED_SEND_MS);
    pc_puts("SENT ");
    pc_puts(numbers);
    pc_putc(' ');
    pc_puts(OPS[op]);
    pc_puts("\r\n");
}

/* Long press (or "@" from the PC): the operation line alone goes to the FPGA,
 * so its reply shows whether the FPGA still keeps A,B. */
static void probe_fpga(void)
{
    while (sent_once && ms_now - last_op_ms < REPLY_GAP_MS) {
        time_update();
    }
    uint32_t op = op_index;
    fpga_puts_crlf(OPS[op]);
    time_update();
    last_op_ms = ms_now;
    sent_once = 1;
    led_flash(LED_SEND_MS);
    pc_puts("PROBE ");
    pc_puts(OPS[op]);
    pc_puts("\r\n");
}

static void handle_line(const char *line, int too_long, int rx_error)
{
    if (rx_error) {
        pc_puts("ERR LINE rx\r\n");
    } else if (too_long) {
        pc_puts("ERR LINE long\r\n");
    } else if (line[0] == '?' && line[1] == '\0') {
        pc_report_op(op_index);
        pc_report_numbers();
    } else if (line[0] == '!' && line[1] == '\0') {
        send_to_fpga();
    } else if (line[0] == '@' && line[1] == '\0') {
        probe_fpga();
    } else if (!is_number_line(line)) {
        pc_puts("ERR LINE format\r\n");
    } else {
        uint32_t i = 0U;
        do {
            numbers[i] = line[i];
        } while (line[i++] != '\0');
        pc_report_numbers();
    }
}

int main(void)
{
    power_init();
    pins_init();
    time_init();
    pc_uart_init();

    pc_puts("MSPM0_CALC ready OP ");
    pc_puts(OPS[op_index]);
    pc_puts("\r\n");

    char line[LINE_MAX + 1U];
    uint32_t len = 0U;
    int too_long = 0;
    int rx_error = 0;
    int btn_raw = 0;            /* 1 = pressed */
    int btn_stable = 0;
    uint32_t btn_since = 0U;
    int press_waiting = 0;      /* one press seen, a second one may still come */
    uint32_t press_ms = 0U;

    for (;;) {
        time_update();

        /* S2: a press counts after the level is stable for DEBOUNCE_MS.
         * A second press within DOUBLE_MS sends. A first press still held
         * after LONG_MS checks. Otherwise the single press moves to the next
         * operation when DOUBLE_MS has passed. */
        int raw = (GPIOA->DIN31_0 & BUTTON_PIN) == 0U;
        if (raw != btn_raw) {
            btn_raw = raw;
            btn_since = ms_now;
        } else if (raw != btn_stable && ms_now - btn_since >= DEBOUNCE_MS) {
            btn_stable = raw;
            if (raw) {
                if (press_waiting && ms_now - press_ms <= DOUBLE_MS) {
                    press_waiting = 0;
                    send_to_fpga();
                } else {
                    press_waiting = 1;
                    press_ms = ms_now;
                }
            }
        }
        if (press_waiting && btn_stable && ms_now - press_ms >= LONG_MS) {
            press_waiting = 0;              /* still held: long press */
            probe_fpga();
        } else if (press_waiting && !btn_stable && ms_now - press_ms > DOUBLE_MS) {
            press_waiting = 0;
            if (++op_index == OP_COUNT) {
                op_index = 0;
            }
            pc_report_op(op_index);
            led_flash(LED_OP_MS);
        }

        /* PC: collect one line; CR or LF ends it, empty lines are ignored */
        while (!(UART0->STAT & UART_STAT_RXFE_MASK)) {
            uint32_t d = UART0->RXDATA;
            char c = (char)(d & UART_RXDATA_DATA_MASK);
            if (d & (UART_RXDATA_FRMERR_MASK | UART_RXDATA_PARERR_MASK |
                     UART_RXDATA_BRKERR_MASK | UART_RXDATA_OVRERR_MASK)) {
                rx_error = 1;
            }
            if (c == '\r' || c == '\n') {
                if (len > 0U || too_long || rx_error) {
                    line[len] = '\0';
                    handle_line(line, too_long, rx_error);
                }
                len = 0U;
                too_long = 0;
                rx_error = 0;
            } else if (len < LINE_MAX) {
                line[len++] = c;
            } else {
                too_long = 1;
            }
        }

        if (led_on && (int32_t)(ms_now - led_off_ms) >= 0) {
            GPIOA->DOUTCLR31_0 = LED_PIN;
            led_on = 0;
        }
    }
}
