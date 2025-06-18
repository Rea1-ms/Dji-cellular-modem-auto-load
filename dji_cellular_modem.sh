#!/bin/bash

# ==============================================================================
# 脚本 v12 (最终交叉验证版)
# 描述: 此版本解决了 V11 中因 sysfs 结构假设错误导致的 find 命令失败问题。
#       采用全新的“交叉验证”逻辑：先锁定目标设备根路径，然后遍历所有
#       ttyUSB 设备，反向检查其硬件路径是否隶属于目标设备。
#       这是目前逻辑上最严谨、最不可能出错的版本。
# ==============================================================================

set -e # 如果任何命令失败，脚本将立即退出

# --- 配置 ---
VENDOR_ID="2ca3"
PRODUCT_ID="4006"
NEW_ID_STRING="2ca3 4006 0 2c7c 0125"

# --- 颜色定义等辅助函数... ---
GREEN='\033[0;32m'; YELLOW='\033[1;33m'; RED='\033[0;31m'; NC='\033[0m'
log_info() { echo -e "${GREEN}[INFO]${NC} $1"; }; log_action() { echo -e "${YELLOW}[ACTION]${NC} $1"; }
log_warn() { echo -e "${YELLOW}[WARN]${NC} $1"; }; log_error() { echo -e "${RED}[ERROR]${NC} $1"; }

# --- 主逻辑 ---

# 1. 检查权限和设备
if [[ $EUID -ne 0 ]]; then log_error "需要 root 权限。"; exit 1; fi
log_info "检查设备 ${VENDOR_ID}:${PRODUCT_ID}..."
if ! lsusb -d "${VENDOR_ID}:${PRODUCT_ID}" &>/dev/null; then log_error "未找到设备。"; exit 1; fi
log_info "设备已连接。"

# 2. 幂等性检查 (V10 的逻辑已很完美)
log_info "检查设备是否已配置..."
WWAN_INTERFACE=$(ls -1 /sys/class/net/ 2>/dev/null | grep '^ww' | head -n 1)
if [ -n "$WWAN_INTERFACE" ]; then
    USB_DEVICE_PATH=$(dirname $(readlink -f "/sys/class/net/${WWAN_INTERFACE}/device" 2>/dev/null || true))
    if [ -f "${USB_DEVICE_PATH}/idVendor" ] && grep -q "${VENDOR_ID}" "${USB_DEVICE_PATH}/idVendor" && grep -q "${PRODUCT_ID}" "${USB_DEVICE_PATH}/idProduct"; then
        log_info "设备已配置完毕，网络接口 '${WWAN_INTERFACE}' 由目标设备提供。无需操作。"; exit 0;
    fi
fi

log_info "设备尚未配置，开始执行驱动设置流程..."

# 3. 步骤 1: 绑定到 usbserial (V10 的逻辑已很完美)
if ! ls /dev/ttyUSB* &>/dev/null; then
    log_action "未发现 ttyUSB 设备，加载 usbserial 并执行绑定..."; modprobe -v usbserial "vendor=0x${VENDOR_ID}" "product=0x${PRODUCT_ID}"
    log_info "正在等待系统创建 ttyUSB 设备..."; sleep 2 # 简单等待，后续逻辑会验证
else
    log_info "ttyUSB 设备已存在，跳过绑定到 usbserial。";
fi

# 4. 步骤 2: 动态识别并解绑数据接口 - **FIXED: 全新的交叉验证逻辑**
log_info "动态查找需要解绑的数据接口 (交叉验证模式)..."

# 4a. 首先，精准定位我们目标设备的根路径
TARGET_DEVICE_PATH=""
for dev_path in /sys/bus/usb/devices/*; do
    if [ -f "$dev_path/idVendor" ] && [ "$(cat "$dev_path/idVendor")" == "$VENDOR_ID" ] && \
       [ -f "$dev_path/idProduct" ] && [ "$(cat "$dev_path/idProduct")" == "$PRODUCT_ID" ]; then
        TARGET_DEVICE_PATH=$(readlink -f "$dev_path") # 使用 realpath 获取规范路径
        log_info "已锁定目标设备根路径为: ${TARGET_DEVICE_PATH}"
        break
    fi
done
if [ -z "$TARGET_DEVICE_PATH" ]; then log_error "无法在 sysfs 中定位目标设备！"; exit 1; fi

# 4b. 遍历所有 ttyUSB，检查其“出身”是否属于目标设备
log_info "正在筛选隶属于目标设备的 ttyUSB..."
TARGET_TTY_LIST=""
for tty_dev in /dev/ttyUSB*; do
    tty_basename=$(basename "$tty_dev")
    # 获取此 tty 设备的硬件路径
    tty_hardware_path=$(readlink -f "/sys/class/tty/${tty_basename}/device")
    # 检查硬件路径是否以目标设备根路径开头
    if [[ "$tty_hardware_path" == "${TARGET_DEVICE_PATH}"* ]]; then
        log_info "  - ${tty_basename} -> 属于目标设备"
        TARGET_TTY_LIST+="${tty_basename} "
    else
        log_info "  - ${tty_basename} -> 忽略 (属于其他设备)"
    fi
done

if [ -z "$TARGET_TTY_LIST" ]; then log_error "在目标设备下未找到任何 ttyUSB* 子设备！"; exit 1; fi

# 4c. 从筛选后的安全列表中，取最后一个
LAST_TTY_BASENAME=$(echo "$TARGET_TTY_LIST" | tr ' ' '\n' | sort -V | tail -n 1)
log_info "已确定操作目标为白名单中的最后一个设备: ${GREEN}${LAST_TTY_BASENAME}${NC}"

# 4d. 后续逻辑使用这个绝对不会错的 tty 设备名
INTERFACE_TO_UNBIND=$(basename $(dirname $(readlink -f "/sys/class/tty/${LAST_TTY_BASENAME}/device")))
if [ -z "$INTERFACE_TO_UNBIND" ]; then log_error "无法解析出 USB 接口路径！"; exit 1; fi

log_info "成功识别到要解绑的接口路径是: ${GREEN}${INTERFACE_TO_UNBIND}${NC}"
UNBIND_PATH="/sys/bus/usb/drivers/usbserial_generic/unbind"
if [ -e "/sys/bus/usb/drivers/usbserial_generic/${INTERFACE_TO_UNBIND}" ]; then
    log_action "从 usbserial_generic 解绑接口 ${INTERFACE_TO_UNBIND}..."; echo "${INTERFACE_TO_UNBIND}" > "${UNBIND_PATH}"; sleep 1
else
    log_warn "接口 ${INTERFACE_TO_UNBIND} 未被 usbserial_generic 绑定。";
fi

# 5. 步骤 3 & 最终验证 (不变)
if ! lsmod | grep -q "^qmi_wwan"; then log_action "加载 qmi_wwan 驱动..."; modprobe -v qmi_wwan; fi
log_action "将设备对接到 qmi_wwan 驱动..."; echo "${NEW_ID_STRING}" > /sys/bus/usb/drivers/qmi_wwan/new_id; sleep 2
log_info "正在进行最终验证..."; WWAN_INTERFACE_FINAL=$(ls -1 /sys/class/net/ 2>/dev/null | grep '^ww' | head -n 1)
if [ -n "$WWAN_INTERFACE_FINAL" ]; then log_info "成功！网络接口 '${WWAN_INTERFACE_FINAL}' 已准备就绪。"; else log_error "脚本执行完毕，但未能找到任何移动宽带网络接口。"; exit 1; fi

log_info "自动化配置完成。"
