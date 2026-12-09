# MSPM0_LED — LP-MSPM0C1104 bare-metal LED blink

TI LP-MSPM0C1104 LaunchPad(MSPM0C1104: Cortex-M0+ 24 MHz, Flash 16 KB, SRAM 1 KB)의 첫 프로그램이다. 레지스터를 직접 쓰고(TI DriverLib 미사용) PlatformIO로 빌드한다. LED1이 500 ms마다 깜빡이고, S2 버튼을 누르고 있는 동안 100 ms마다 깜빡인다.

## 구성

| 파일 | 내용 |
|---|---|
| `platformio.ini` | 설치된 ARM 플랫폼(`ststm32`) 위에 직접 만든 보드 파일로 빌드, framework 없음. TI 헤더·링커 스크립트 경로, `__MSPM0C1104__`, 올리기 명령 |
| `boards/lp_mspm0c1104.json` | 보드 정의: Cortex-M0+, 24 MHz, Flash 16 KB, RAM 1 KB. PlatformIO에는 MSPM0 플랫폼이 없다 |
| `link_flags.py` | TI GCC 예제와 같은 링크 옵션 `-nostartfiles --specs=nano.specs`. 없으면 C 라이브러리 시작 코드가 `exit()`와 약 1 KB 데이터를 끌어와 SRAM을 넘는다 |
| `src/main.c` | GPIOA·TIMG14 전원 켜기, PA22 출력, PA16 입력(내부 pull-up), TIMG14(24 MHz, 16bit)로 지연. 이 칩에는 SysTick이 없다(아래 결과) |
| `src/startup_mspm0c110x_gcc.c` | TI mspm0-sdk의 GCC 시작 코드(벡터 표·Reset_Handler) 원본 그대로 |

TI 파일(레지스터 헤더·링커 스크립트)은 `~/.platformio/packages/framework-mspm0-ti/`에 있다. 받은 TI 저장소 커밋은 그 폴더의 `SOURCE.json`에 있다. 올리기 도구는 `~/.platformio/packages/tool-openocd-xpack/`(xPack OpenOCD 0.12.0-7, MSPM0 flash driver 포함)이다.

## 핀 (TI LaunchPad 예제 `gpio_toggle_output`·`gpio_software_poll`, 설명서 SLAU908)

| 신호 | 핀 | 비고 |
|---|---|---|
| LED1 | PA22 | J7 점퍼 연결 필요. 예전 E2 판 보드는 PA4 |
| S2 버튼 | PA16 | 누르면 GND, 외부 저항 없음 → 내부 pull-up |
| UART0 (XDS110 가상 COM) | PA27 TX, PA26 RX | J101 7:8(TX)·5:6(RX). 다음 단계에서 사용 |
| SWD | PA19 SWDIO, PA20 SWCLK | J101 11:12·13:14 |

## 빌드·올리기 (Ubuntu)

```sh
cd /home/sean/Embedded_System/Bare_Metal/platformIO/MSPM0_LED
~/.platformio/penv/bin/pio run                 # 빌드
~/.platformio/penv/bin/pio run -t upload       # XDS110으로 올림
```

- 보드를 처음 꽂으면 Windows 관리자 PowerShell에서 `usbipd list`로 XDS110(VID:PID `0451:bef3`)의 BUSID를 찾아 `usbipd bind --busid <BUSID>`를 한 번 실행한다. 그 뒤 Ubuntu에서 `bash /home/sean/Basic_SoC_implementation/6_SoC/8bit_SoC/scripts/wsl_usb.sh attach 0451:bef3`로 붙인다.
- 올리기는 main flash(0x0000_0000~)만 쓴다. 부팅 설정 영역(NONMAIN, 0x41C0_0000)은 이 프로그램에 들어 있지 않으므로 쓰지 않는다. 그 영역을 잘못 쓰면 칩이 잠길 수 있다.

- `platformio.ini`의 `upload_command`는 한 줄로 쓴다. 여러 줄로 쓰면 PlatformIO가 첫 줄(`openocd`)만 실행해 `Can't find openocd.cfg`로 실패한다.

보드 결과(2026-11-10):

1. 첫 판(SysTick 지연)은 올리기·검증은 됐지만 LED가 깜빡이지 않았다. 디버거로 보니 첫 1 ms 대기에서 멈춰 있었다(PC 0x130). SysTick 레지스터는 값을 써도 0으로 읽히고 세지 않았다. TI 헤더에는 `SysTick_IRQn`이 있지만 이 칩(CPUID 0x410CC601, Cortex-M0+ r0p1)에는 SysTick이 없다.
2. TIMG14로 바꾼 판: LED 핀 출력이 바뀌는 것을 디버거로 확인했고, LED 깜빡임과 S2를 누를 때 빨라짐을 사용자가 확인했다. TIMG14·TIMG8·TIMA0은 모두 16bit였다.

빌드 결과(TIMG14 판): 경고 0.
