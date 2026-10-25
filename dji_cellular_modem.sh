#!/bin/bash
set -e # 若任何命令以非零状态退出，则立即终止脚本。

# --- 只读配置 ---
readonly VENDOR_ID="2ca3"
readonly PRODUCT_ID="4006"
readonly NEW_ID_STRING="2ca3 4006 0 2c7c 0125"
readonly GENERIC_NEW_ID_PATH="/sys/bus/usb-serial/drivers/generic/new_id"

# --- 辅助函数 ---
GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; NC='\033[0m'
log_info() { echo -e "${GREEN}[INFO]${NC} $1"; }
log_action() { echo -e "${YELLOW}[ACTION]${NC} $1"; }
log_warn() { echo -e "${YELLOW}[WARN]${NC} $1"; }
log_error() { echo -e "${RED}[ERROR]${NC} $1"; }

# --- 脚本开始 ---

# 1. 预备检查
if [[ $EUID -ne 0 ]]; then log_error "需要 root 权限。"; exit 1; fi
log_info "检查设备 ${VENDOR_ID}:${PRODUCT_ID}..."
if ! lsusb -d "${VENDOR_ID}:${PRODUCT_ID}" &>/dev/null; then log_error "未找到设备。"; exit 1; fi
log_info "设备已连接。"

# 检查必要的内核模块支持
log_info "验证内核模块是否支持目标设备模式..."
if ! modinfo qmi_wwan | grep -q 'v2C7Cp0125'; then
    log_error "内核模块 'qmi_wwan' 缺少对目标设备别名 (usb:v2C7Cp0125...) 的支持。"
    exit 1
fi
log_info "内核模块 'qmi_wwan' 提供了必要的支持。"

# 2. 识别目标设备路径
# 锁定目标设备的绝对 sysfs 路径, 用于后续所有操作。
TARGET_DEVICE_PATH=""
for dev_path in /sys/bus/usb/devices/*; do
    if [ -f "$dev_path/idVendor" ] && [ "$(cat "$dev_path/idVendor")" == "$VENDOR_ID" ] && \
       [ -f "$dev_path/idProduct" ] && [ "$(cat "$dev_path/idProduct")" == "$PRODUCT_ID" ]; then
        TARGET_DEVICE_PATH=$(readlink -f "$dev_path")
        break
    fi
done
if [ -z "$TARGET_DEVICE_PATH" ]; then log_error "无法确定目标设备的 sysfs 路径。"; exit 1; fi
log_info "目标设备路径已锁定: ${TARGET_DEVICE_PATH}"

# 3. 幂等性检查
# 验证调制解调器是否已完全配置并激活。
log_info "检查是否存在已配置的 qmi_wwan 接口..."
WWAN_INTERFACE=$(ls -1 /sys/class/net/ 2>/dev/null | grep '^ww' | head -n 1)
if [ -n "$WWAN_INTERFACE" ]; then
    IF_HW_PATH=$(readlink -f "/sys/class/net/${WWAN_INTERFACE}/device" 2>/dev/null || true)
    if [[ "$IF_HW_PATH" == "${TARGET_DEVICE_PATH}"* ]]; then
        log_info "活动的网络接口 '${WWAN_INTERFACE}' 已由目标设备提供。无需操作。"
        exit 0
    fi
fi
log_info "设备尚未完全配置。继续执行设置流程。"

# 4. 绑定至 usbserial 驱动 (如需要)
# 检查目标设备是否已关联任何 ttyUSB 接口。
is_already_bound=false
log_info "检查目标设备上现有的 usbserial 绑定情况..."
for tty_dev in /dev/ttyUSB*; do
    [ ! -e "$tty_dev" ] && continue
    tty_hardware_path=$(readlink -f "/sys/class/tty/$(basename "$tty_dev")/device")
    if [[ "$tty_hardware_path" == "${TARGET_DEVICE_PATH}"* ]]; then
        log_info "目标设备已绑定至 $(basename "$tty_dev")。"
        is_already_bound=true
        break
    fi
done

if [ "$is_already_bound" = false ]; then
    log_action "正在将目标设备绑定至 usbserial 驱动..."
    modprobe -v usbserial "vendor=0x${VENDOR_ID}" "product=0x${PRODUCT_ID}"

    # 驱动已加载时，重新传入设备参数不会生效，需要主动添加识别规则。
    if [ ! -w "$GENERIC_NEW_ID_PATH" ]; then
        log_error "通用串口驱动的设备识别入口不可写，请检查内核是否启用通用串口支持。"
        exit 1
    fi
    log_action "正在将目标设备加入通用串口驱动的识别列表..."
    if ! printf '%s %s\n' "$VENDOR_ID" "$PRODUCT_ID" > "$GENERIC_NEW_ID_PATH"; then
        log_error "添加目标设备的串口识别规则失败。"
        exit 1
    fi

    sleep 2 # 等待 udev 事件处理。
else
    log_info "跳过 usbserial 绑定步骤。"
fi

# 5. 从 usbserial_generic 解绑数据接口
# 通过交叉引用动态识别要解绑的正确接口。
log_info "识别需要解绑的数据接口..."
TARGET_TTY_LIST=""
for tty_dev in /dev/ttyUSB*; do
    [ ! -e "$tty_dev" ] && continue
    tty_hardware_path=$(readlink -f "/sys/class/tty/$(basename "$tty_dev")/device")
    if [[ "$tty_hardware_path" == "${TARGET_DEVICE_PATH}"* ]]; then
        TARGET_TTY_LIST+="$(basename "$tty_dev") "
    fi
done

if [ -z "$TARGET_TTY_LIST" ]; then log_error "未能为目标设备找到任何 ttyUSB 接口。"; exit 1; fi

# 从已验证的列表中，选取最后一个。
LAST_TTY_BASENAME=$(echo "$TARGET_TTY_LIST" | tr ' ' '\n' | sort -V | tail -n 1)
log_info "选定的操作目标接口: ${LAST_TTY_BASENAME}"

# 解析 tty 设备对应的 USB 接口路径 (例如 2-2:1.4)。
INTERFACE_TO_UNBIND=$(basename $(dirname $(readlink -f "/sys/class/tty/${LAST_TTY_BASENAME}/device")))
if [ -z "$INTERFACE_TO_UNBIND" ]; then log_error "无法解析 tty 对应的 USB 接口路径。"; exit 1; fi

log_info "已解析出用于解绑的接口路径: ${INTERFACE_TO_UNBIND}"
UNBIND_PATH="/sys/bus/usb/drivers/usbserial_generic/unbind"

if [ -e "/sys/bus/usb/drivers/usbserial_generic/${INTERFACE_TO_UNBIND}" ]; then
    log_action "正在从 usbserial_generic 解绑接口 ${INTERFACE_TO_UNBIND}..."
    echo "${INTERFACE_TO_UNBIND}" > "${UNBIND_PATH}"
    sleep 1
else
    log_warn "接口 ${INTERFACE_TO_UNBIND} 未被 usbserial_generic 绑定。跳过。"
fi

# 6. 绑定至 qmi_wwan 驱动并进行最终验证
log_action "正在将设备绑定至 qmi_wwan 驱动..."
if ! lsmod | grep -q "^qmi_wwan"; then modprobe -v qmi_wwan; fi
echo "${NEW_ID_STRING}" > /sys/bus/usb/drivers/qmi_wwan/new_id
sleep 2

log_info "验证网络接口创建情况..."
WWAN_INTERFACE_FINAL=$(ls -1 /sys/class/net/ 2>/dev/null | grep '^ww' | head -n 1)
if [ -n "$WWAN_INTERFACE_FINAL" ]; then
    log_info "成功: 网络接口 '${WWAN_INTERFACE_FINAL}' 已就绪。"
else
    log_error "失败: 未能创建 qmi_wwan 网络接口。请检查内核日志。"
    exit 1
fi

log_info "配置完成。"
