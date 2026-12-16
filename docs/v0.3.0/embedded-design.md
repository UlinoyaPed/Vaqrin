# v0.3.0 嵌入式框架与平台设计

> [ADR-030-19 首版范围](simplification.md)。一个 Led 类型，直接 ESP-IDF；普通配置不造成类型分裂。

状态：目标设计；示例为未来 API，未编译、未上板。以 ESP32-S3 / ESP-IDF 为首个主要移植目标，STM32Cube HAL 作为另一平台。具体 SDK、板卡、引脚和电气参数由项目验证。

## 1. 架构及首版选择

Application → emb 语义设备 → 薄 ESP-IDF 封装。STM32Cube HAL 与通用跨平台 HAL 放到后续，不阻塞首版。避免自行实现寄存器驱动、SDK LL 绑定和复杂多后端选择。板级常量和普通实参走同一条驱动路径。单位换算、极性转换等纯计算在值已知时可提前完成；SDK 自己维护的句柄、时钟、内存、外设分配和错误仍须遵守实际运行期合同。以后若存在性能瓶颈，再针对个别外设评估 LL/MMIO；不得在 SDK 管理的外设上未经协调混用直接寄存器写入。

首版只需要设备 API、ESP-IDF 薄桥、板级映射与测试替身；不先承诺跨平台包边界。平台选择为项目构建配置，不在每个操作中动态选择后端；无强制虚函数或堆分配。

## 2. 直接 OOP 构造

### 2.1 固定接线与运行期选择

```vaqrin
import (emb)

func showPair(otherPin: i32) !void {
    var a = emb.Led(15)!;
    var b = emb.Led(otherPin, {activeLow: true})!;
    a.on#()!;
    b.on#()!;
}
```

若 15 可用且第一次申请成功，传入 15 作为 otherPin 时，第二次申请返回 Busy，传播错误时自动释放 a。两路构造均成功时，两次 on 都使用同一份方法定义。引脚来源和极性不改变类型。现场读取可直接写 `emb.Led(readPin()!)!`；读取失败时不会申请资源。

### 2.2 只保留操作需要的数据

```vaqrin
pub class LedOptions {
    pub var activeLow: bool = false;
    pub var initialOn: bool = false;
}
```

提供一参和二参两个普通 init 入口，二参形式的第二项固定为 LedOptions。一参入口等价于传入 `LedOptions{}`，两者共用一次初始化流程。选项按值读取，构造完成后修改调用方选项不会改变设备。选项类无 init，不含资源。首版不要求先建配置对象、硬件清单或 Plan。

| 信息 | 保存位置 | 原因 |
| --- | --- | --- |
| pin | 私有 GPIO 输出所有者的 const 字段，或由其已有句柄提供 | 写入和释放使用同一资源，Led 不另存一份可修改的 pin |
| activeLow | Led 私有 const 布尔字段 | 每次输出只转换一次，允许动态极性 |
| initialOn | 只在初始化时读取 | 产生初始电平，成功后只保留当前逻辑请求 |
| 最近成功请求的开关值 | Led 私有 var 字段 | 为 toggle 提供依据，不能当作输入采样 |
| 关闭与释放进度 | GPIO 输出所有者 | move 转移唯一所有权，close 与析构用同一清理路径 |

唯一写入路径按以下顺序执行（伪代码）。GPIO 层只接收物理电平，不再反相。初始化也使用相同的换算规则，输出使能顺序由平台合同决定。

```text
on()     → set(true)
off()    → set(false)
toggle() → set(!lastAccepted)

set(requested):
    physical = requested != activeLow
    output.write(physical)  // 失败立即返回错误
    lastAccepted = requested
```

驱动不得因缓存值相同而跳过显式写入。写入报错时保持上一成功请求，不能据此推断硬件未改变；状态无法安全继续使用时进入 §4 的恢复路径。构造内部的 GPIO 所有者负责校验、申请、配置和部分失败，不把仍需关闭的资源放进只读字段。

### 2.3 静态优化的边界

固定高有效接线下，局部 `Led(15)` 的 on 理想情况下可将常数 15 和 1 直接传入 SDK。对于 `Led(pin)`，即使 pin 未知，默认极性仍可能折叠。两者都没有按“静态或动态”选择实现的运行期分支。先让薄包装、简单转换对优化器可见；未跨包内联时按普通函数调用执行。禁止为了折叠而跳过资源检查、错误处理或可观察的 SDK 调用。

跨模块传递、装进容器或把地址交给外部代码都可能使存储保留。按[实施计划 C](implementation-plan.md)分别测量局部指令、对象布局和整机开销。需要编译期强制约束的数组容量等另走已有泛型机制，不新增 Led 的引脚类型参数。

板载资源可以提供 board.StatusLed()!、board.RgbLed()!、board.BootButton()! 等工厂，自动绑定板级配置，调用仍遵守所有权规则。板卡预设不能被视为每块 ESP32-S3 都具有相同接线。

## 3. 语义化设备、渐进式配置与逻辑信号

GPIO Output 表达物理电平，Led/Button/Servo 表达逻辑动作。独立 Signal 和其他设备可以后续抽出。极性只转换一次。常见接线用短构造，非默认值放在选项聚合里。配置值与设备所有者分离，但不强制每次先构造 Config。

```vaqrin
var light = emb.Led(15, {activeLow: true, initialOn: false})!;
var key = emb.Button(16, {activeLow: false,
    pull: gpio.Pull.Down, debounce: 20ms})!;
```

考虑初始电平、输出使能前锁存、上下拉、驱动强度、开漏、复用、保持/关闭状态、睡眠、唤醒、校准、辅助信号、电源、复位与启动顺序。默认 LED 初始无效、按钮常见接地上拉并可配置消抖（具体默认值按板卡/设备合同）。硬件实际毛刺和上电默认状态仍依赖芯片及外部电路。输出请求状态/输出锁存值/实测输入明确区分；toggle 不能默认声称原子。关闭策略可支持 inactive/hold/high-Z，必须与真实资源释放和安全要求一致。

首批只交付 LED、Button 和 PWM/Servo 的最小操作；其余候选能力见下列设计空间：LED on/off/set/toggle；Button isPressed/pollEvent/waitForPress/waitForRelease，按需 click/longPress 等；继电器 energize/deenergize 与最小切换间隔；舵机频率、脉宽范围、角度限位、反向/校准，disable 不等价于断电；电机速度、方向、刹车/滑行与死区；RGB/RGBW 色序、亮度、gamma、缓冲区与刷新；ADC 校准与 raw/voltage；蜂鸣器音调、时长；其他传感器与显示器按协议提供 read/write/draw/flush 等。设备实际可用能力受 SDK、芯片、外设及接线限制。

## 4. 硬件资源所有权与冲突

同一资源的查询与申请是一次同步操作，所有设备走同一个所有权域。重复占用返回 Busy；静态上能证明重叠时最多提示，不改变程序是否可执行。已释放的引脚可顺序复用。未接入此域的外部 C/SDK 调用不在静态或运行期独占保证内；能复用 SDK 的分配机制时不要加一套相互矛盾的登记。普通设备操作不重复查询登记表。

所有者不可复制，move 转移令牌、不重新配置。初始化失败按下述规则处理可能已生效的当前阶段，再逆序回收此前取得的资源；SDK 确认停止使用后才能清除登记、释放它持有地址的稳定存储。成功 close 可重复调用；未能确认停机时保留登记，拒绝新操作，仅允许重试关闭或按驱动合同报告。deinit 不能返回失败：如不能证明安全释放，将仍占用的资源及其稳定控制块留在驱动管理下、记录故障，不静默标为可复用。没有安全回收路径的形态不得进入首版。

```vaqrin
{
    var light = emb.Led(15)!;
    light.on#()!;
}
var motor = emb.Servo(15)!; // 前提是先前确已释放，且当前板支持该用途
```

### 失败时谁负责释放（ADR-030-20 提案）

以 PWM 已取得引脚和通道、启动调用返回错误为例。桥接层依据 SDK 合同区分“确定未生效”和“可能已生效”。前者直接回滚先前阶段，后者先执行该阶段允许的停机或状态确认。若无法确认，保留通道、引脚及仍被引用的存储，连同恢复所需的句柄移交驱动管理。构造调用者只收到错误，不能要求它对未返回的对象调用 close。首次可能产生副作用前就应准备好保存故障状态的空间。

重试从尚未完成的清理步骤继续，已释放项不得再释放。只有不再被依赖的资源才能重新分配。驱动内部恢复和存活对象的 close 由单一所有者负责，不能同时清理。此规则不要求新增公开状态类型或每次写 GPIO 时查表。

高级公开资源令牌、intoPin、复用外设的动态策略与异步 DMA 后续独立验收；首版不把取消或关闭失败交给悬空的调用栈对象。

## 5. 自动验证与参数计算

构造内部验证纯配置、申请、初始化；能提前计算的值可以提前算，不改变运行期板级校验和资源所有权。没有必须暴露的 Plan 类型。可选资源预览/报告及下列自动选择策略均非首版门槛。自动选择适合可替换资源（定时器、通道、分频、时钟源、DMA），已焊接引脚不可任意改变。Auto/Fixed/Prefer/AtLeast/AtMost 为候选选择策略，只用于有实际意义的配置；固定和上下界失败报错，偏好允许明确回退，实际频率/通道/分辨率可查询。共享定时器不得因一个设备重配而破坏其他设备。SDK 内部分配不可控时，不承诺精确静态通道号；验证实际资源与配置。

```vaqrin
var pwmOut = pwm.Output(17, {frequency: 5kHz})!;
pwmOut.setDuty#(50pct)!;
```

PWM 的频率容差、分辨率、时钟改变、低功耗与共享条件必须通过平台合同明确。初期不要求所有驱动公开 Auto 选择策略。

## 6. 后续：组合、总线、I/O、异步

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
        var light = emb.Led(15, {activeLow: true, initialOn: false})!;

        var button = emb.Button(
            16, {debounce: 20ms},
        )!;

        var motor = emb.Servo(
            17, {frequency: 50Hz, minPulse: 600us,
                 maxPulse: 2400us, initialAngle: 0deg},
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
    };

    door.run#()!;
}
```

requestedOpen 记录最近一次成功接受的目标角度请求，不是门已到位的实测状态；灯输出若失败不会自动撤销已经成功提交的舵机动作。初始角度也只是请求，实际运动、校准与限位需要设备验证。若应用要求反馈闭环或故障联锁，应明确加入传感器和状态机，不能由普通 RAII 或 object 隐含保证。底层设备仅保存运行期操作所需的配置和状态；外层 object 直接写接线参数。对象在 main 中构造，字段 ! 沿 main 的既有错误边界传播，失败先清理已构造字段（ADR-030-28）；普通作用域内存活，重复求值可能产生多个实例；不自动保证全局唯一或硬件资源独占。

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
var rgb = emb.NeoPixel(48, 1, {brightness: 20pct,
    order: emb.ColorOrder.GRB})!;
rgb.fill#(color.Red);
rgb.show#()!;
```

```vaqrin
var servo = emb.Servo(17, {frequency: 50Hz,
    minPulse: 600us, maxPulse: 2400us,
    minAngle: 0deg, maxAngle: 180deg})!;
servo.setAngle#(90deg)!;
```

舵机脉宽与角度范围仅为校准示例，不能保证具体型号机械限位；GPIO15/16/17/48 仅示意。show# 同步返回时传输不再使用调用者可修改缓冲区；异步必须持有缓冲区/事务。完整代码还需导入相应包/后缀并采用定稿文法。

## 8. 平台移植与构建

ESP32-S3 Xtensa 需核对 Espressif LLVM 工具链及 target triple/CPU/features；RISC-V ESP32 系列另做 ABI/SDK 验证；不能依据 LLVM 支持某架构就认定 C ABI、链接和固件已可用。复用 ESP-IDF CMake/组件、sdkconfig、bootloader、partition、flash/monitor；Vaqrin 先输出静态库/obj，C app_main 桥接 Vaqrin 入口，再改善工程工具体验。STM32 复用 Cube HAL、启动文件、链接脚本和对应工具链。保留桌面目标及 freestanding 既有行为。平台能力模型逐步从 OS 判断解耦 heap/clock/task/mutex/network/fs/interrupt 等；不一次重写运行时。

验证 C ABI 标量、窄整数、64 位、浮点、指针、聚合布局、回调方向及外部符号；FFI 薄桥优先减少绑定复杂度。ESP-IDF 管理系统资源、时钟和 FreeRTOS；time.Duration / monotonic clock / sleep 接入平台，区分 ticks 和微秒时间；内存考虑 Internal RAM、PSRAM、DMA 能力和对齐，不能假定任意 Vec 可用于 DMA。RTOS 任务、队列、锁、通知与 ISR 路径按 SDK 合同。CMake 输出、串口日志、USB-JTAG/OpenOCD、调试信息验证后再扩展便利命令（vaqc new/build/flash/monitor 等候选，非当前 CLI）。Wi-Fi/BLE/USB/复杂音频先复用官方 SDK。

参见 [v0.2.0 平台说明](../platforms.md)；此前源码检查发现平台检测偏桌面，C ABI 支持架构、heap、clock 和 task 路径需扩展。实施前在新基线重新审计，不能把旧快照结论当作最新源码验收。
