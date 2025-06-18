# DJI Cellular 模块 (一代) Linux 自动配置脚本

一个用于在 Linux 系统上自动配置大疆 Cellular 模块 (一代) 驱动模式的脚本。

## 项目目的

默认情况下，大疆 Cellular 模块 (一代) 在接入主流 Linux 发行版时，其 USB 模式通常不被正确识别为即用型网络设备。用户需要手动执行一系列复杂的驱动切换操作，才能使其作为蜂窝网络接口（WWAN）工作。

本项目旨在将此流程完全自动化，提供一个稳定、可靠的解决方案，实现即插即用。

## 测试环境与适用范围

本项目在以下环境中测试成功：

*   **硬件平台**: 树莓派5
*   **操作系统**: Ubuntu 25.04 aarch64 Kernel: 6.14.0-1005-raspi 
*   **目标设备**: 大疆Cellular模块一代

## 使用方法

### 1. 手动执行 (用于调试或单次使用)

a. 将脚本文件（例如 `dji_cellular_modem.sh`）下载至本地。

b. 授予执行权限：
   ```bash
   chmod +x dji_cellular_modem.sh
   ```

c. 插入模块，然后以 `root` 权限执行脚本：
   ```bash
   sudo ./dji_cellular_modem.sh
   ```

   成功后，即可在桌面网络管理器中设置新的移动宽带连接。

### 2. udev 自动化 (推荐的永久方案)

a. 将脚本移动至系统路径：
   ```bash
   sudo mv ./dji_cellular_modem.sh /usr/local/sbin/
   ```

b. 创建 `udev` 规则文件：
   ```bash
   sudo nano /etc/udev/rules.d/99-dji-cellular.rules
   ```

c. 写入以下单行规则：
   ```
   ACTION=="add", ATTR{idVendor}=="2ca3", ATTR{idProduct}=="4006", RUN+="/usr/local/sbin/dji_cellular_modem.sh"
   ```

d. 重新加载规则使之生效：
   ```bash
   sudo udevadm control --reload-rules
   sudo udevadm trigger
   ```
   此后，每次插入该模块时，系统将自动在后台完成配置。

## 技术原理与致谢

本项目的核心技术原理与手动操作步骤，完全源自以下技术文章的分享。在此对原作者青空游云的探索和无私分享表示最诚挚的感谢。

*   **大疆社区技术贴: [4G图传模块用于Linux系统上网尝试（含详细步骤）](https://bbs.dji.com/pro/detail?tid=342171)**

该脚本的编写几乎全部由AI完成，但已经经过作者的测试，在此声明。

## 许可证

MIT