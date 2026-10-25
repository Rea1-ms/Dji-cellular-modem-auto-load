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

   脚本会主动添加模块的串口识别规则，兼容通用串口驱动已经加载的情况，无需再手动执行补充命令。该操作只修改当前系统的驱动绑定，不会修改模块固件。

### 2. udev 自动化 (推荐的永久方案)

a. 将脚本复制至系统路径，同时设置执行权限：
   ```bash
   sudo install -m 755 ./dji_cellular_modem.sh /usr/local/sbin/dji_cellular_modem.sh
   ```

   设备规则会直接执行脚本，必须有执行权限。仅使用解释器手动运行成功，不代表设备规则也能直接执行成功。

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
   sudo udevadm trigger --action=add --subsystem-match=usb --attr-match=idVendor=2ca3 --attr-match=idProduct=4006
   ```
   此后，每次插入该模块时，系统将自动在后台完成配置。

   上述规则只匹配设备添加事件，因此立即触发时需要显式指定添加动作。驱动识别完成后，还需在网络管理器中开启已保存移动宽带连接的自动拨号。

## 香橙派实测记录

本仓库另有 orangepi-aipro.md（香橙派实测文档），记录华为定制系统上的联网、测速、自启、有线共享及无线调试配置，以及串口识别、执行权限和连接配置名称三个问题的排查过程。远程调试、自动供网、模块拔插恢复和重启恢复均已实测通过。

## 技术原理与致谢

本项目的核心技术原理与手动操作步骤，完全源自以下技术文章的分享。在此对原作者青空游云的探索和无私分享表示最诚挚的感谢。

*   **大疆社区技术贴: [4G图传模块用于Linux系统上网尝试（含详细步骤）](https://bbs.dji.com/pro/detail?tid=342171)**

该脚本的编写几乎全部由AI完成，但已经经过作者的测试，在此声明。

## 许可证

MIT
