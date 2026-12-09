# Link flags for the bare-metal MSPM0 build (see platformio.ini).
Import("env")

env.Append(LINKFLAGS=["-nostartfiles", "--specs=nano.specs"])
