#!/bin/bash
#
# Yojigen OS — kiwi 镜像内 chroot 配置脚本
#
# 由 kiwi 在 chroot 里以 root 执行，工作目录是镜像的 /。
#
# ⚠️ kiwi 用 set -e 跑本脚本：一条命令非零退出 = 整个构建中止。
#    所以每一条可能失败的都要兜住（`|| true`），而不是靠运气。
#
# ⚠️ 这里【不装包、不改包清单】——那是 yojigen.kiwi 的事。
#    这个脚本只做「装完之后必须做的配置」。
set -euo pipefail

# shellcheck disable=SC2154  # kiwi_iname / kiwi_profiles 由 kiwi 在构建时注入
echo "==== Yojigen OS config.sh: [$kiwi_iname] profile=[$kiwi_profiles] ===="

# ============================================================
#  1. 清掉机器相关状态
# ============================================================
# machine-id 必须清空：同一个 UUID 在网络上出现两次，systemd 会拒绝启动
# journald 和 networkd，而且 DHCP 会冲突。
#
# ⚠️ 写成【空文件】而不是删掉：机器上不存在 /etc/machine-id 会触发
#    ConditionFirstBoot，而在只读根上那个条件不起作用（systemd 文档里
#    四种状态的区别，见 machine-id(5)）。空文件是镜像该有的那种。
rm -f /etc/machine-id
: > /etc/machine-id

rm -f /var/lib/systemd/random-seed

# NetworkManager 的持久化连接不该进镜像（同一个 UUID 会被两台机器抢）
rm -f /etc/NetworkManager/system-connections/*.nmconnection 2>/dev/null || true

# ============================================================
#  2. $releasever：两条路都要
# ============================================================
# 实测（2026-12-01，fedora:45 容器里）：
#
#   ① 只改 os-release 的 VERSION_ID=0.1.0，其它不动
#        → $releasever 仍然解析成 45 ✓
#        因为 generic-release 提供 system-release(45)，libdnf 从那儿读
#
#   ② 卸掉全部 fedora-release-*（没人提供 system-release*）
#        → $releasever 变成字面量 `$releasever`
#        → metalink URL 直接 404：
#          repo=updates-released-f$releasever
#
#   ③ 再补一个 /etc/dnf/vars/releasever 写 45
#        → 恢复 ✓
#
# 所以：generic-release 是主路（yojigen.kiwi 里装了它），这个文件是兜底。
# ⚠️ 两个都要。只靠 os-release 不行 —— 那是我最开始以为的，实测否掉了。
#
# ⚠️ 这个 45 必须和 yojigen.kiwi 的 <release-version> 一致。
#    scripts/check-kiwi.py 会校验。
if [ ! -s /etc/dnf/vars/releasever ]; then
    mkdir -p /etc/dnf/vars
    echo "45" > /etc/dnf/vars/releasever
fi

# ============================================================
#  3. GRUB 行为对齐 Fedora 官方安装
# ============================================================
# ⚠️ grub2-editenv 在构建环境里会失败：
#      grub2-editenv: error: failed to get canonical path of `overlay'
#    因为此时根文件系统还不是最终镜像的分区。而 set -e 会让构建中止。
#    grubenv 本身只是 1 KiB 的文本块，直接造一个合法的空块就够。
#
# ⚠️ 但这里【不写 /etc/default/grub】—— 那是 grub2-mkconfig 的输入，
#    而 kiwi 的 BLS 生成会自己处理 cmdline。写了反而两份。
mkdir -p /boot/grub2
if [ ! -f /boot/grub2/grubenv ]; then
    {
        printf '# GRUB Environment Block\n'
        head -c 1003 /dev/zero | tr '\0' '#'
    } > /boot/grub2/grubenv 2>/dev/null || true
fi

# ============================================================
#  4. 首启扩盘
# ============================================================
# 扩盘完全由 kiwi 的 dracut 模块 kiwi-repart 在 initramfs 阶段完成
# （dracut-kiwi-oem-repart，由 <oem-resize>true</oem-resize> 触发）。
# 它在挂载 root 之前就重分区并把文件系统撑满，systemd 起来时盘已经是满的。
#
# ⚠️ 不要写 /etc/repart.d/50-root.conf 想用 systemd-repart 兜底。
#    ReiNAS 试过，结果是每次启动都报：
#      [FAILED] Failed to start systemd-repart.service
#    因为那个配置只有 [Partition] Type=root，没有动作，systemd-repart
#    无事可做就非零退出 —— 而真正的扩盘早就做完了。
#    那个单位纯属多余，还制造了一条永久失败记录。

# ============================================================
#  5. 账号
# ============================================================
# 默认（生产形态）：root 锁定密码，SSH 只认公钥。
# 开发形态（build.sh --root-password，待实现）：root 设密码。
#
# ⚠️ 当前状态是「安全但进不去」——镜像里既没有密码也没有公钥。
#    这是 D-007 记过的缺口，不是 bug。真正的解法是首启向导或
#    装机时注入公钥，那件事还没做。
#
# 生产形态：锁定 root，但保留账号可用（物理控制台能单步救援）
passwd -d root 2>/dev/null || true
passwd -l root 2>/dev/null || true

# systemd-firstboot 会在首启问 locale / timezone / root 密码。
# 镜像里已经有了这些，别让它再问一遍。
if [ -f /usr/lib/systemd/system/systemd-firstboot.service ]; then
    systemctl disable systemd-firstboot.service >/dev/null 2>&1 || true
fi

# ============================================================
#  6. 服务默认状态
# ============================================================
# ⚠️ chroot 里没有运行中的 systemd，systemctl enable 可能返回非零。
#    每条都要兜底。
systemctl enable sshd.service           >/dev/null 2>&1 || true
systemctl enable NetworkManager.service >/dev/null 2>&1 || true
systemctl disable debug-shell.service   >/dev/null 2>&1 || true
systemctl disable bluetooth.service     >/dev/null 2>&1 || true
systemctl disable ModemManager.service  >/dev/null 2>&1 || true

# 目标：多用户（无图形）。desktop profile 由 GNOME 的包自己设 graphical.target，
# 这里只在没有 display-manager 时兜底。
systemctl set-default multi-user.target >/dev/null 2>&1 || true

# ============================================================
#  7. SSH 基线
# ============================================================
# 默认只认公钥。这是「生产形态」的一半 —— 另一半是镜像里没有公钥，
# 所以默认进不去。见第 5 节的说明。
mkdir -p /etc/ssh/sshd_config.d
cat > /etc/ssh/sshd_config.d/10-yojigen.conf <<'EOF'
# Yojigen OS 的 SSH 基线。05- 开头的会覆盖这里（开发构建用）。
PermitRootLogin prohibit-password
PasswordAuthentication no
KbdInteractiveAuthentication no
UseDNS no
ClientAliveInterval 60
EOF
chmod 0644 /etc/ssh/sshd_config.d/10-yojigen.conf

# ============================================================
#  8. SELinux
# ============================================================
# 保持 enforcing。构建期改过文件上下文（overlay 铺进来的），
# 所以首启要重标签一次。那个标记文件由 systemd 的
# selinux-autorelabel 消费，跑完自己删掉。
touch /.autorelabel 2>/dev/null || true

# ============================================================
#  9. 品牌：os-release 由 overlay 铺进来，这里只校验它到位了
# ============================================================
# 为什么不在这里 printf 生成：overlay 里的文件是普通文本，
# 改品牌直接编辑、git diff 看得清改了什么。
# 而写在这里的话，改一次品牌要读 60 行 shell。
if [ ! -f /usr/lib/os-release ]; then
    echo "!! overlay 没把 /usr/lib/os-release 铺进镜像" >&2
    echo "!! 检查 kiwi/root/ 是否存在、以及 kiwi/ 根目录下是不是只有一个 *.kiwi" >&2
    exit 1
fi

# os-release 必须能被两个路径读到：/usr/lib/os-release（真身）
# 和 /etc/os-release（软链）。Fedora 的 filesystem 包建那个软链，
# 但如果 overlay 覆盖了文件本身，要确认软链还指得对。
if [ ! -e /etc/os-release ]; then
    ln -sf ../usr/lib/os-release /etc/os-release
fi

# 身份自检：这几行不该是 Fedora 的
if grep -q '^ID=fedora$' /usr/lib/os-release; then
    echo "!! /usr/lib/os-release 还是 Fedora 的原版，overlay 没生效" >&2
    exit 1
fi

# ============================================================
# 10. 清理
# ============================================================
# ⚠️ rpm-excludedocs 已经在装包阶段就排除了文档，这里清的是缓存和日志。
#    两者不重复：excludedocs 管「装什么」，这里管「装完之后留下的垃圾」。
rm -rf /var/cache/dnf/* /var/cache/libdnf5/* 2>/dev/null || true
rm -f /root/.bash_history
history -c 2>/dev/null || true

echo "==== Yojigen OS config.sh done ===="
