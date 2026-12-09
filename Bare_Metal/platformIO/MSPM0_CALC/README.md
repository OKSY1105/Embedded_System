# MSPM0_CALC — S2 버튼으로 연산을 고르는 8bit SoC 계산기 요청기

TI LP-MSPM0C1104로 8bit SoC 계산기(Zybo Z7-20 FPGA)에 계산 요청을 보낸다. PC 화면에서는 숫자 A·B만 넣고, 넣은 숫자는 MSPM0 보드에 저장된다. 나머지는 보드의 S2 버튼으로 한다.

- S2 한 번: 다음 연산. ADD → SUB → MUL → DIV → POW → GCD → SQR → ADD 순서이고 처음에는 ADD다. 두 번 누름과 구별하려고 누른 뒤 1초가 지나야 바뀐다.
- S2를 1초 안에 두 번: 저장된 숫자와 지금 연산을 FPGA로 보낸다.
- S2를 1초 이상 누름: 확인. 숫자 없이 지금 연산 줄만 FPGA로 보낸다. FPGA가 `ERR NOARG`로 답하면 A·B가 지워진 것이다(Zybo BTN0 reset). 계산 결과로 답하면 A·B가 남아 있는 것이다. FPGA는 reset을 스스로 알리지 않으므로, 화면은 이 확인으로 reset을 보여 준다.

화면에는 지금 연산, MSPM0에 저장된 숫자, FPGA에 저장된 A·B가 표시되지만, 화면에서 연산을 바꾸거나 보낼 수는 없다(2026-11-10 사용자 결정). MSPM0 reset(S1)은 보드가 시작 줄을 다시 보내므로 화면이 바로 "없음 — MSPM0 reset으로 지워짐"으로 표시한다. 레지스터를 직접 쓰고(TI DriverLib 미사용) PlatformIO로 빌드한다. 빌드 환경은 [MSPM0_LED](../MSPM0_LED/README.md)와 같다.

계산기 규약은 8bit SoC 저장소의 `6_SoC/8bit_SoC/02_design/calculator.md`(115200 bps 8E1, 숫자 줄 `A,B` 뒤 연산 줄, 응답 최대 15자)다. POW·GCD·SQR을 실물에서 쓰려면 Zybo의 v2 비트스트림과 MSPM0 v2 펌웨어가 필요하다.

## 연결

```
PC 화면 ──"A,B"(숫자를 고칠 때)──▶ XDS110 USB ──▶ MSPM0 UART0 (보드 기본 연결), MSPM0이 저장
MSPM0 ──"OP SUB", "NUM 10,20", "SENT 10,20 SUB"──▶ PC 화면
S2 두 번: MSPM0 PA24 (J1 5번) ──"A,B" CR LF, 연산 CR LF, 115200 8E1──▶ Zybo Pmod JC 2번 (FPGA RX)
Zybo Pmod JC 1번 (FPGA TX) ──▶ Nucleo D0 → LCD, ST-LINK 가상 COM → PC 화면(결과 비교)
```

| 신호 | MSPM0 보드 | 상대편 | 비고 |
|---|---|---|---|
| FPGA로 보내기 | J1 5번 (PA24) | Zybo Pmod JC 2번 (W15, FPGA RX) | 핀 하나로 만든 소프트웨어 UART, 보내기만 한다 |
| GND | J2 20번 | Zybo Pmod JC의 비어 있는 GND(5번 또는 11번) | 공통 접지. Nucleo GND가 한쪽을 쓰면 다른 쪽에 꽂는다 |
| PC 연결 | USB (XDS110) | PC | J101 점퍼는 기본 그대로(UART0 = PA27 TX·PA26 RX, J101 7:8·5:6) |

- FPGA RX(JC 2번)에는 보내는 쪽이 하나만 연결되어야 한다. 그동안 쓰던 USB-UART 변환기(FT232R)의 TX 선은 JC 2번에서 뺀다.
- FPGA의 응답은 MSPM0이 읽지 않는다. 응답은 지금처럼 JC 1번 → Nucleo D0로 가서 LCD에 표시되고, STM32가 디버그 출력(`#n FPGA> 응답`)으로 PC에 알린다.
- 모든 신호는 3.3 V다.

핀 근거: TI 설명서 SLAU908B 4.1절 회로도. J1: 1 3V3, 2 PA25, 3 PA26(UART RX), 4 PA27(UART TX), 5 PA24, 6 PA28, 7 PA6, 8 PA22(LED), 9 PA11, 10 PA0. J2: 11 PA20(SWCLK), 12 PA23, 13 PA2, 14 PA4, 15 PA18, 16 NRST, 17 PA19(SWDIO), 18 PA17, 19 PA16(S2), 20 GND.

## 버튼과 LED

| 부품 | 핀 | 동작 |
|---|---|---|
| S2 | PA16 | 한 번 = 1초 뒤 다음 연산, 1초 안에 두 번 = 보내기, 1초 이상 누름 = 확인(연산 줄만). 누름은 20 ms 안정 뒤 한 번으로 센다. 누르면 GND, 내부 pull-up |
| S1 | NRST | 리셋 버튼이다(회로도 "RESET Button"). 누르면 프로그램이 처음부터 시작해 연산이 ADD로, 저장된 숫자가 없음으로 돌아간다 |
| LED1 | PA22 (J7) | 연산이 바뀔 때 60 ms, FPGA로 보낼 때 300 ms 켜짐 |

- 회로도에서 S2 옆에 `BSL_INVOKE`(부트로더 진입)가 표시되어 있다. 전원을 켜거나 리셋할 때는 S2를 누르고 있지 않는다.

## 동작 (`src/main.c`)

| PC → MSPM0 | MSPM0이 하는 일 | MSPM0 → PC |
|---|---|---|
| (시작) | | `MSPM0_CALC ready OP ADD` |
| `10,20` | 숫자 저장 | `NUM 10,20` |
| `?` | | `OP ADD`, `NUM 10,20`(없으면 `NUM none`) |
| (S2 한 번, 1초 동안 두 번째 누름 없음) | 연산을 다음 것으로 | `OP SUB` |
| (S2 1초 안에 두 번) 또는 `!` | 마지막 연산 줄을 보낸 뒤 5 ms가 지났는지 확인 → FPGA에 `10,20` CR LF, `SUB` CR LF | `SENT 10,20 SUB` |
| (숫자 없이 두 번) | 보내지 않음 | `ERR NONUM` |
| (S2 1초 이상) 또는 `@` | 마지막 연산 줄 뒤 5 ms 확인 → FPGA에 지금 연산 줄만 | `PROBE ADD` |
| 형식이 다른 줄 / 16자 이상 / 수신 오류 | 저장하지 않음 | `ERR LINE format` / `long` / `rx` |

- `!`·`@`는 시험 스크립트용이다. 화면에는 이 기능이 없다.
- 숫자 줄 형식은 `-?d{1,3},-?d{1,3}`만 확인한다. 범위(−128~127)는 화면과 FPGA가 확인한다.
- 시간: TIMG14가 BUSCLK(24 MHz)를 16bit로 센다(2.73 ms마다 한 바퀴). 이 칩에는 SysTick이 없다. 2026-11-10 보드에서 SysTick 레지스터가 쓰기 뒤에도 0으로 읽히고 세지 않았다(TI 헤더에는 `SysTick_IRQn`이 있다). TIMG14·TIMG8·TIMA0은 모두 16bit였다(디버거로 LOAD에 0xFFFFFFFF를 쓰고 읽어 0xFFFF).
- PC UART0: 115200 8N1. 클록 BUSCLK 24 MHz, 16배 표본, IBRD 13·FBRD 1(115,163 bps, −0.03%). 설정 순서는 TI DriverLib `DL_UART_init`·`DL_UART_configBaudRate`와 같다.
- FPGA 소프트웨어 UART: 115200 8E1(start, 데이터 8bit LSB 먼저, even parity, stop 1). 비트 경계는 프레임 시작부터 `(k + 1) × 208.33` CPU 클록에 둔다(표를 컴파일 때 계산해 루프에 나눗셈이 없다). 기다리는 루프 한 번이 약 12클록이므로 경계의 흔들림은 비트 길이의 약 6%다.
- 클록 오차: 내부 SYSOSC는 −2%~+1.2%다. 11비트 프레임의 수신 허용 오차(약 4%) 안이다. 보드에서 PC UART와 FPGA UART가 모두 오류 없이 동작했다. 디버거로 TIMG14 속도를 WSL 시계와 비교한 값(24.6~25.2 MHz)은 WSL 시계가 Windows 시계보다 약 1.4% 느리게 가고 흔들려서 클록 오차의 근거로 쓰지 않는다.

## PC 화면 (`pc/mspm0_calc_ui.py`)

```sh
cd /home/sean/Embedded_System/Bare_Metal/platformIO/MSPM0_CALC
bash mspm0_calc_ui.sh                       # USB 두 장치를 붙이고 Windows 화면에 창을 엶. 끝낼 때 Ctrl+C
python3 -B pc/mspm0_calc_ui.py --fake       # 하드웨어 없이 화면 확인(가짜 "S2 한 번"·"S2 두 번" 버튼이 보임)
python3 -B pc/mspm0_calc_ui.py --list-ports
```

- 화면 `http://localhost:8770`: 연산 7칸(현재 연산 강조), A·B 입력(−128~127 정수만, 고치면 0.3초 뒤 보드에 저장), "MSPM0 보드에 저장된 숫자"(MSPM0 reset이면 "없음 — MSPM0 reset으로 지워짐"), "FPGA 계산기에 저장된 A·B"(모름 / 마지막으로 보낸 값 / 없음 — reset으로 지워짐 / 있음(이 화면이 보낸 값은 아님)), 결과 표(보낸 숫자, 연산, 기대값, LCD 줄, 판정 — 확인 줄은 "FPGA에 A·B 유지"나 "없음"을 표시하고 ok/FAIL 수에 넣지 않는다), 기록. 보내기 버튼은 없다.
- FPGA 칸은 응답으로 정한다: 보낸 숫자에 응답이 오면 "그 값", 확인에 `ERR NOARG`가 오면 "없음", 화면을 켠 직후에는 "모름".
- 기대값은 화면 안의 계산(규약 3·4절: 몫은 0 방향, 나머지는 A의 부호, DIV에서 B = 0이면 `ERR DIV0`; POW signed16 넘침은 `ERR OVER`, 음수 지수는 `ERR RANGE`; GCD는 절댓값의 최대공약수, SQR은 B를 사용하지 않는 정수 제곱근이며 음수 A는 `ERR RANGE`)이다. STM32 줄이 1초 안에 오지 않으면 "응답 없음"으로 FAIL이다. FPGA 응답과 MSPM0의 `SENT` 줄은 거의 동시에 오므로 어느 쪽이 먼저 와도 짝을 맞춘다.
- 포트는 USB ID로 찾는다: XDS110 `0451:bef3`의 interface 0(Application/User UART), ST-LINK `0483:*`. `--mspm0-port`·`--stm32-port`(`none` 가능)로 직접 지정할 수 있다.
- 시리얼 포트 하나는 프로그램 하나만 연다. 8bit SoC의 `calc_ui.py`나 miniterm이 ST-LINK 포트를 쓰고 있으면 먼저 끝낸다.

v1 자체 시험(2026-11-10, 하드웨어 없음): `--fake`(가짜 MSPM0·FPGA·STM32, 가짜 MSPM0은 펌웨어와 같은 S2 한 번·두 번 규칙, FPGA 응답은 화면과 다른 방법으로 계산, 보낼 때마다 응답과 `SENT` 줄의 순서를 바꿈)로 화면 API를 시험했다. 숫자 없이 두 번 → 보내지 않음(`ERR NONUM`), 한 번 누름은 보내지 않음, 8줄(S2 순환 DIV → ADD, `ERR DIV0`, `-7,2`·`7,-2` 나눗셈, `-128,-128` MUL, `-128,-1` DIV) 모두 ok, 나머지 부호 결함 2줄 FAIL, 응답 없음 결함 8줄 FAIL, 범위 밖·숫자 아님 입력 4종은 저장하지 않음. reset 경우: 확인 → "유지 (127,127)", 가짜 Zybo BTN0 뒤 확인 → `ERR NOARG`·"없음", 다시 보내기 → 값이 채워짐, 가짜 MSPM0 S1 → 저장 숫자 "없음"·연산 ADD·기록 표시, 그 뒤 두 번 → `ERR NONUM`. 첫 판(Enter 보내기)의 자체 시험에서 FPGA 응답이 `SENT` 줄보다 먼저 오면 버리는 문제를 찾아 고쳤다.

## 빌드·올리기 (Ubuntu)

```sh
cd /home/sean/Embedded_System/Bare_Metal/platformIO/MSPM0_CALC
~/.platformio/penv/bin/pio run                 # 빌드
~/.platformio/penv/bin/pio run -t upload       # XDS110으로 올림
```

- 보드를 처음 꽂으면 Windows 관리자 PowerShell에서 `usbipd bind --busid <BUSID>`를 한 번 실행한다(XDS110 `0451:bef3`). 그 뒤 `bash /home/sean/Basic_SoC_implementation/6_SoC/8bit_SoC/scripts/wsl_usb.sh attach 0451:bef3`로 WSL에 붙인다.
- 올리기는 main flash(0x0000_0000~)만 쓴다. 부팅 설정 영역(NONMAIN, 0x41C0_0000)은 이 프로그램에 없으므로 쓰지 않는다. 그 영역을 잘못 쓰면 칩이 잠길 수 있다.

- `platformio.ini`의 `upload_command`는 한 줄로 쓴다. 여러 줄로 쓰면 PlatformIO가 첫 줄(`openocd`)만 실행해 `Can't find openocd.cfg`로 실패한다(2026-11-10).

빌드 결과(2026-11-10, S2 길게 확인 판): 경고 0, Flash 2,024 B, RAM 48 B(스택 제외), NONMAIN 섹션 없음.

## 보드 시험 결과 (2026-11-10)

1. 올리기: XDS110 펌웨어 3.0.0.26, SWD로 Cortex-M0+ 확인, 쓰기·검증 OK. MSPM0_LED로 LED 깜빡임과 S2 누를 때 빨라짐을 확인했다(사용자 관찰, SysTick을 TIMG14로 바꾼 뒤).
2. PC 연결(FPGA 연결 전): 시작 줄 `MSPM0_CALC ready OP ADD`, `?` → `OP ADD`, 형식 오류·16자 줄 → `ERR LINE`. 글자가 깨지지 않아 UART0 115200과 24 MHz 가정이 맞았다. 화면에서 S2를 누를 때마다 `OP SUB` → `OP MUL` → `OP DIV` → `OP ADD`가 표시됐다.
3. FPGA 연결: 첫 시도에서는 STM32 줄이 하나도 오지 않아 "응답 없음"이었다(디버거로 PA24 출력 설정은 정상, 배선 문제로 판단, 사용자가 배선을 다시 함). 배선 뒤 PC 시험 명령으로 `10,20` → `!` → STM32 `#5 FPGA> ADD:30`, `-7,2` → `!` → `ADD:-5`.
4. 화면과 S2 두 번 보내기(사용자 조작): `-7,2` SUB → `SUB:-9`, MUL → `MUL:-14`, `10,2` MUL → `MUL:20`, `10,5` MUL → `MUL:50`, ADD → `ADD:15`, DIV → `DIV Q:2 R:0`, 6줄 모두 ok.
5. 확인 기능(S2 길게 확인 판): PC 시험 명령으로 `10,5` → `!` → `ADD:15`, 이어서 `@` → `PROBE ADD`, STM32 `ADD:15`(FPGA가 A·B를 유지). Zybo BTN0 뒤 확인(`ERR NOARG` 기대)은 사용자 조작으로 확인한다.
