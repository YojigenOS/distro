# 第一次用 kiwi 构建成功

**2026-12-03。** 第六次尝试，全绿。

```
run 47059490861   9 分 41 秒   六个 step 全 success
```

## 产物（实测）

| 文件 | 大小 |
|---|---|
| `yojigenos.x86_64-0.1.0.raw.xz` | **436 MiB** |
| `yojigenos.x86_64-0.1.0.install.iso` | **692 MiB** |
| 镜像内容（解压后挂载量的） | **556 MiB** |

## 镜像里到底是什么（`rpm --root=` 实测）

```
包总数 245（Generic profile，显式 72 个）
release 包  只有 generic-release{,-common}-45-0.4   ← 没有 fedora-release
kernel-core        7.3.6-300.fc45
kernel-modules     7.3.6-300.fc45
kernel-modules-core 7.3.6-300.fc45
linux-firmware     20261124-1.fc45
btrfs-progs        7.1-1.fc45
grub2-efi-x64      2.12-83.fc45
shim-x64           16.1-7
systemd            262.2-1.fc45
NetworkManager     1.58.1-3.fc45
tzdata             2026f-1.fc45
```

## 体积构成

```
/usr/lib/modules     183 MiB    ← 内核模块，占了三分之一
/usr/lib/firmware     57 MiB
/usr                  532 MiB
/etc                   25 MiB
                     ─────
                      556 MiB
```

## 两个开关真的生效了

这是这一趟最值得记的一条 —— 它们不是文档摆设：

```
$ du -sh /mnt/usr/share/man /mnt/usr/share/doc
0  /mnt/usr/share/man
0  /mnt/usr/share/doc

$ find /mnt/usr/share/man -type f | wc -l
0

$ ls /mnt/usr/share/locale
en  en_CA  en_GB  en_US  locale.alias     ← 只有 5 项
```

对照：`distro/var/minimal/rootfs-x86_64`（旧的那条路）里
`usr/share/man` 有 1588 个文件、`usr/share/locale` 有 66 个语言目录。
**同一样东西，新的构建方式一个字节都不装。**

判据是「装的时候就不写」，不是「装完再删」——
`<rpm-excludedocs>` 落到 dnf5 的 `tsflags=nodocs`。

## 身份

```
$ cat /mnt/etc/os-release
NAME="Yojigen OS"
ID=yojigenos
ID_LIKE="fedora"
VERSION_ID=0.1.0
PLATFORM_ID="platform:f45"

$ cat /mnt/etc/dnf/vars/releasever
45
```

## 分区表

```
p1 p.legacy    2.0 MiB     ← BIOS 兼容
p2 p.UEFI    512.0 MiB     ← ESP
p3 p.lxboot 1024.0 MiB     ← /boot
p4 p.lxroot 6652.0 MiB     ← btrfs 根（@root / home / var / srv）
```

和 ReiNAS 的布局一致 —— 混合 GPT，BIOS 和 UEFI 都能引导。

## 六次构建踩的坑

按时间顺序，每一个都是「构建成功但产物不对」或者「跑到很晚才炸」：

| # | 症状 | 原因 | 判据 |
|---|---|---|---|
| 1 | `conflicts with fedora-release-identity` | `fedora-repos` 要 `system-release(45)`，求解器先选了 Fedora 那套 | image 段加 `<ignore name="fedora-release-*"/>` |
| 2 | 同样的冲突，但换了个包名 | `<ignore>` 只作用于 image 那次事务；`fedora-release` 是 **bootstrap** 阶段被 dnf5 拖进来的 | bootstrap 段也 ignore + 显式装 `generic-release` |
| 3 | `Failed to open timezone file '/usr/share/zoneinfo/Asia/Shanghai'` | `<timezone>` 是**全局** preferences，但 `tzdata` 只在 Server 段 | tzdata 移到 Core |
| 4 | 跑了 28 分钟后 `xz: Cannot set the file group` | raw 是 root 建的，`xz` 写输出要 chgrp | `sudo xz` |
| 5 | `only a single file can be uploaded` | `archive: false` 时一个 artifact 只能一个文件 | 校验和拆成单独 artifact |
| — | （成功） | | |

**其中 1、2、3 都变成了静态检查**（`scripts/check-kiwi.py`）：
第 3 条改成了 `check_global_preferences_deps()` 那条规则，
以后写 `<timezone>` / `<keytable>` 而忘了对应包，本地就报。

## 还没验的

| 项 | 状态 |
|---|---|
| **QEMU 里真启动** | ❌ 没跑过。产物在，但没启动验证 |
| `dnf install` 在目标系统里能用 | ❌ 没跑过 |
| Secure Boot | ❌ 没跑过 |
| 首启扩盘 | ❌ 没跑过 |
| Server / Desktop profile | ❌ 只建过 Generic |
| aarch64 | ❌ 只建过 x86_64 |

**第一条是最要紧的。** 这个项目一贯的判据是「建得出 ≠ 起得来」——
见 `记录-第一个能用的交付物`。现在只证明了前者。
