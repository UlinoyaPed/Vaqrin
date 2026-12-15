# v0.3.0 嵌入式框架与平台设计

> [ADR-030-19 简化提案（待确认）](simplification.md)　首版 Led(pin) 采用统一布局，静态实例显式选择。第 4 节冲突由库处理，静态重叠诊断可选。

状态：目标设计；示例为未来 API，未编译、未上板。以 ESP32-S3 / ESP-IDF 为首个主要移植目标，STM32Cube HAL 作为另一平台。具体 SDK、板卡、引脚和电气参数由项目验证。

## 1. 架构及首版选择

Application → emb 语义设备 → HAL/平台封装 → 官方 SDK。首版直接使用 ESP-IDF 和后续 STM32Cube HAL，避免自行实现寄存器驱动、SDK LL 绑定和复杂多后端选择。SDK 后端可静态特化参数，与动态/静态配置是独立维度。静态已知的 GPIO、极性、参数转换、频率、支持能力检查尽可能提前计算；SDK 自己维护的句柄、时钟、内存、外设分配和错误仍须遵守实际运行期合同。以后若存在性能瓶颈，再针对个别外设评估 LL/MMIO；不得在 SDK 管理的外设上未经协调混用直接寄存器写入。

包边界（暂定）：emb（常见设备）、hal/gpio、hal/pwm、hal/i2c、hal/spi、hal/serial 等（通用合同）；esp、stm32（平台）；board（开发板映射、保留资源、板载设备）；mock（宿主测试）；stdlib 的 meta、time、units、mem 等保持通用。平台选择为项目构建配置，不在每个操作中动态选择后端；无强制虚函数或堆分配。

## 2. 直接 OOP 构造

不使用强制 wiring/Hardware/hw/main(hw)、公开 Plan、StaticLed/DynamicLed 两套设备名称。普通对象、类成员、RAII 与泛型绑定即为基本模型。对于具体装置，可以用 object 表达式将接线、校准、状态和方法直接组织在同一个即时匿名类实例中；无特殊单例机制或强制静态存储。param 优先使用静态绑定，运行期表达式自然产生运行期绑定；初始状态、业务参数不是 param。具体类型与统一表示见[语言规范草案](specification-draft.md)。

```vaqrin
import (emb, time)
import suffix (time.*, units.*)

func main() !void {
    var light = emb.Led(15, activeLow: true)!;
    var key = emb.Button(16, debounce: 20ms)!;
    var motor = emb.Servo(17, frequency: 50Hz)!;
    var extra = emb.Led(readPin()!)!;

    for {
        key.waitForPress#()!;
        light.toggle#()!;
        extra.toggle#()!;
        motor.setAngle#(90deg)!;
        key.waitForRelease#()!;
    }
}
```

静态 Led(15, activeLow: true) 的 on#() 目标等价于 SDK 调用 gpio_set_level(15, 0)。动态对象保存实际引脚。既不承诺 SDK 函数被内联成纯寄存器操作，也不强行保存已知配置字段。设备动作是否返回 !void 由 SDK/底层合同决定，不能为追求简洁吞掉错误。

板载资源可以提供 board.StatusLed()!、board.RgbLed()!、board.BootButton()! 等工厂，自动绑定板级配置，调用仍遵守所有权规则。板卡预设不能被视为每块 ESP32-S3 都具有相同接线。

## 3. 语义化设备、渐进式配置与逻辑信号

GPIO Output 处理 high/low/set 的物理电平；Signal 处理 activate/deactivate 的有效极性；Led/Relay/Button/Servo 表达 on/off、energize/deenergize、isPressed、setAngle 等设备语义。极性只转换一次。支持常用默认参数、具名配置、高级配置对象及可组合策略。配置值与设备所有者分离，但不强制每次先构造 Config。

```vaqrin
var light = emb.Led(15, activeLow: true, initialOn: false)!;
var reset = gpio.Signal(12, activeLow: true)!;
reset.pulse#(10ms)!;

var key = emb.Button(16, activeLow: false,
    pull: gpio.Pull.Down, debounce: 20ms)!;
```

考虑初始电平、输出使能前锁存、上下拉、驱动强度、开漏、复用、保持/关闭状态、睡眠、唤醒、校准、辅助信号、电源、复位与启动顺序。默认 LED 初始无效、按钮常见接地上拉并可配置消抖（具体默认值按板卡/设备合同）。硬件实际毛刺和上电默认状态仍依赖芯片及外部电路。输出请求状态/输出锁存值/实测输入明确区分；toggle 不能默认声称原子。关闭策略可支持 inactive/hold/high-Z，必须与真实资源释放和安全要求一致。

设备至少提供必要的操作：LED on/off/set/toggle；Button isPressed/pollEvent/waitForPress/waitForRelease，按需 click/longPress 等；继电器 energize/deenergize 与最小切换间隔；舵机频率、脉宽范围、角度限位、反向/校准，disable 不等价于断电；电机速度、方向、刹车/滑行与死区；RGB/RGBW 色序、亮度、gamma、缓冲区与刷新；ADC 校准与 raw/voltage；蜂鸣器音调、时长；其他传感器与显示器按协议提供 read/write/draw/flush 等。设备实际可用能力受 SDK、芯片、外设及接线限制。

## 4. 硬件资源所有权与冲突

所有设备所有者不可复制，move 转移所有权而不重复初始化。构造获取并配置硬件，失败逆序回滚，close#() 可显式报告错误，deinit 自动清理，intoPin() 等消费型接口可交还资源。消费失败必须明确定义是释放资源还是返回原拥有值；不得失去仍处于活动 DMA/中断中的内存或句柄。析构无法返回错误时必须有安全、明确的策略（等待、取消、保留控制块等按设备合同），不能假装成功释放。

```vaqrin
var pin = board.takePin#<15>()!;
var light = emb.Led(move pin, activeLow: true)!;
var pin = (move light).intoPin()!;
var input = gpio.Input(move pin)!;
```

高级资源令牌 API 示例；直接 Led(15)! 默认代为获取。不可复制令牌须来自唯一可信获取入口，不能由用户凭空构造同一引脚。静态绑定不等于生命周期/资源独占，Led<15> 仍可能实例化两次。构造与释放使用统一资源管理，静态与动态对象共用，实际 check-and-acquire 同步，日常 on/off 等操作无需反复查询表。SDK 驱动的内部所有权机制能够复用则复用，禁止重复或相互冲突的登记；并发、共享与外部 FFI 必须界定。

```vaqrin
var light = emb.Led(15)!;
var motor = emb.Servo(15)!; // 重叠独占资源，应拒绝或返回 Busy
```

```vaqrin
{
    var light = emb.Led(15)!;
    light.on#()!;
}
var motor = emb.Servo(15)!; // 先前资源已释放，合法
```

编译期可检查固定引脚范围/功能、明确重复且生命周期重叠的独占资源、已知的共享约束及资源数量。普通 OOP 代码可能存在分支、递归、并发、动态参数和外部 SDK 分配，不能保证全程序冲突静态判定；不得只扫描所有数字造成顺序复用误报。首版运行期资源管理为必需；静态诊断仅基于可证明事实，不引入全程序资源证明系统。将来可为封闭的集中设备声明或唯一资源令牌提供额外静态验证，但不作为默认使用方式。无法验证外部 C 占用、SDK 私有资源、实际接线；诊断应标明验证范围。

## 5. 自动验证与参数计算

构造路径内部 Validate & Resolve → Acquire → Init，静态参数尽可能在编译期验证和计算；没有必须暴露的 Plan 类型。可选资源预览/报告以后按实际需求提供。自动选择适合可替换资源（定时器、通道、分频、时钟源、DMA），已焊接引脚不可任意改变。Auto/Fixed/Prefer/AtLeast/AtMost 为候选选择策略，只用于有实际意义的配置；固定和上下界失败报错，偏好允许明确回退，实际频率/通道/分辨率可查询。共享定时器不得因一个设备重配而破坏其他设备。SDK 内部分配不可控时，不承诺精确静态通道号；验证实际资源与配置。

```vaqrin
var pwmOut = pwm.Output(17, frequency: 5kHz)!;
pwmOut.setDuty#(50pct)!;
```

PWM 的频率容差、分辨率、时钟改变、低功耗与共享条件必须通过平台合同明确。初期不要求所有驱动公开 Auto 选择策略。

## 6. 组合、总线、I/O、异步

高层设备尽量依赖具体能力接口/泛型，不耦合某一个芯片，例如 OutputPin 的 set(high: bool) !void。可将真实 GPIO、I2C 扩展器、移位寄存器或 Mock 作为输出后端。Inverted、Debounced、Filtered、Calibrated、Limited、Ramped 等策略独立组合，基础设备提供常见默认行为。保持一致的访问权限、错误、时间与资源合同，不强迫普通用户手动组合。

总线控制器和挂载设备分离；I2C 考虑 7/10 位地址、NACK、超时、重复起始、总线恢复；SPI 考虑 CPOL/CPHA、位序、片选极性、频率、双工、锁与 DMA。UART 考虑波特率、流控、帧格式和缓冲；I2S 考虑 PCM 样本类型、采样率、声道及 DMA；Timer/ADC/LEDC/RMT 后续统一合同。设备句柄持有期间总线必须存活，稳定控制块、借用或运行期依赖检查需依据真实生命周期选择。

```vaqrin
var bus = i2c.Master({sda: 8, scl: 9, frequency: 400kHz})!;
var sensor = bus.addDevice#({address: 0x68})!;
var command = [_]u8{0x75};
var result = [1]u8{0};
sensor.writeRead#(command, mut result)!;
```

writeRead、SPI transaction、GPIO Port.write、NeoPixel.fill/show 是有设备语义的组合操作，保留。通用 Kvasir 风格批量操作/寄存器命令重排暂缓，不改变 on/off 的立即执行语义；不承诺跨操作原子性。

poll/tryRead 为立即尝试；wait/read/write/flush 按合同阻塞，区分部分读写、readExact/writeAll、waitIdle，统一超时/取消及总 deadline，避免每次重试延长超时。start... 可返回拥有必要缓冲区或共享控制块的异步操作对象；异步 DMA 未完成不能释放内存，取消/等待必须定义。明确 API 是否分配内存、创建任务、阻塞或重试；默认不隐藏这些开销。固定容量容器不意味着 SDK 本身无堆分配。任务取消优先协作，不直接强杀导致 RAII 丢失。

错误类型建议统一 Busy、Timeout、InvalidPin、Unsupported、ResourceExhausted、Closed、Nack 等类别并保留 SDK 原始错误码。构造失败返回错误，不伪造成功。正常操作返回类型遵照 SDK 合同，不统一强制 ! 或 void。ISR 入口优先使用 SDK 安全队列/通知转交普通任务；回调的效果与捕获、共享状态、中断上下文分别验证。

## 7. 开发板、测试、示例

芯片描述包含外设数量、引脚功能和时钟；板级描述包含实际接线、板载设备及 USB/Flash/PSRAM 等保留资源；应用配置直接绑定在设备对象中。宿主 Mock GPIO、时钟、I2C/SPI、故障注入，验证极性/消抖/超时/初始化失败/释放/并发；不允许 Mock 结果冒充真实硬件验证。

具体装置的引脚与极性、接法、外设类型、时序、校准值密切相关；只提取 Pin 参数并不能提供可靠的通用控制器。一个仅在当前装置使用的控制器采用 [object](specification-draft.md#6-即时匿名类对象-object) 直接组合硬件及其行为：

```vaqrin
import (emb, time)
import suffix (time.*, units.*)

func main() !void {
    var door = object {
        var light = emb.Led(15, activeLow: true, initialOn: false)!;

        var button = emb.Button(
            16,
            debounce: 20ms,
        )!;

        var motor = emb.Servo(
            17,
            frequency: 50Hz,
            minPulse: 600us,
            maxPulse: 2400us,
            initialAngle: 0deg,
        )!;

        var requestedOpen = false;

        pub method# open() !void {
            motor.setAngle#(90deg)!;
            requestedOpen = true;
            light.on#()!;
        }

        pub method# close() !void {
            motor.setAngle#(0deg)!;
            requestedOpen = false;
            light.off#()!;
        }

        pub method# toggle() !void {
            if requestedOpen {
                close#()!;
            } else {
                open#()!;
            }
        }

        pub method# run() !void {
            for {
                button.waitForPress#()!;
                toggle#()!;
                button.waitForRelease#()!;
            }
        }
    }!;

    door.run#()!;
}
```

requestedOpen 记录最近一次成功接受的目标角度请求，不是门已到位的实测状态；灯输出若失败不会自动撤销已经成功提交的舵机动作。初始角度也只是请求，实际运动、校准与限位需要设备验证。若应用要求反馈闭环或故障联锁，应明确加入传感器和状态机，不能由普通 RAII 或 object 隐含保证。底层 Led/Button/Servo 保留 param 特化，外层 object 不需要重复声明配置参数。对象在 main 中构造、普通作用域内存活，重复求值可能产生多个实例；不自动保证全局唯一或硬件资源独占。

对于确实存在多种接线/外设组合的复用需求，优先让命名 class 接收具有相应能力的实际设备所有者，而非只接收 pin 列表。例如以下为接口与泛型推导示意（Light/Button/Actuator 的具体合同需定稿）：

```vaqrin
class DoorController<L: Light, B: Button, M: Actuator> {
    #copy: disabled
    var light: L;
    var button: B;
    var motor: M;

    pub init(light: move L, button: move B, motor: move M) void
        : light(move light), button(move button), motor(move motor) {}

    pub method# open() !void {
        motor.setAngle#(90deg)!;
        light.on#()!;
    }
}
```

实例由调用方按实际接线构造并转移设备所有权。此处不要求为只用一次的装置提供这样的泛型类；设备的实际能力、极性、校准和底层所有权必须由具体设备实现承担。

```vaqrin
var rgb = emb.NeoPixel(48, 1, brightness: 20pct,
    order: emb.ColorOrder.GRB)!;
rgb.fill#(color.Red);
rgb.show#()!;
```

```vaqrin
var servo = emb.Servo(17, frequency: 50Hz,
    minPulse: 600us, maxPulse: 2400us,
    minAngle: 0deg, maxAngle: 180deg)!;
servo.setAngle#(90deg)!;
```

舵机脉宽与角度范围仅为校准示例，不能保证具体型号机械限位；GPIO15/16/17/48 仅示意。show# 同步返回时传输不再使用调用者可修改缓冲区；异步必须持有缓冲区/事务。完整代码还需导入相应包/后缀并采用定稿文法。

## 8. 平台移植与构建

ESP32-S3 Xtensa 需核对 Espressif LLVM 工具链及 target triple/CPU/features；RISC-V ESP32 系列另做 ABI/SDK 验证；不能依据 LLVM 支持某架构就认定 C ABI、链接和固件已可用。复用 ESP-IDF CMake/组件、sdkconfig、bootloader、partition、flash/monitor；Vaqrin 先输出静态库/obj，C app_main 桥接 Vaqrin 入口，再改善工程工具体验。STM32 复用 Cube HAL、启动文件、链接脚本和对应工具链。保留桌面目标及 freestanding 既有行为。平台能力模型逐步从 OS 判断解耦 heap/clock/task/mutex/network/fs/interrupt 等；不一次重写运行时。

验证 C ABI 标量、窄整数、64 位、浮点、指针、聚合布局、回调方向及外部符号；FFI 薄桥优先减少绑定复杂度。ESP-IDF 管理系统资源、时钟和 FreeRTOS；time.Duration / monotonic clock / sleep 接入平台，区分 ticks 和微秒时间；内存考虑 Internal RAM、PSRAM、DMA 能力和对齐，不能假定任意 Vec 可用于 DMA。RTOS 任务、队列、锁、通知与 ISR 路径按 SDK 合同。CMake 输出、串口日志、USB-JTAG/OpenOCD、调试信息验证后再扩展便利命令（vaqc new/build/flash/monitor 等候选，非当前 CLI）。Wi-Fi/BLE/USB/复杂音频先复用官方 SDK。

参见 [v0.2.0 平台说明](../platforms.md)；此前源码检查发现平台检测偏桌面，C ABI 支持架构、heap、clock 和 task 路径需扩展。实施前在新基线重新审计，不能把旧快照结论当作最新源码验收。
