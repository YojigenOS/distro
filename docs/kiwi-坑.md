# kiwi 的坑

从 `0030` 拆出来的长尾细节。决策记录只留「为什么」，这里留「怎么踩的」。

这一份的格式和 ReiNAS 的 `docs/kiwi-pitfalls.md` 相同 —— 因为他们先走了一遍，
而我们【读了它的源码和描述，没有重新踩】。所以下面凡是引用他们的实测，
都标了出处；凡是我们自己量的，标了日期和命令。

---

## 一、`schemaversion` 不能直接对最新 schema 校验

`kiwi/schema/kiwi.rng` 里写死：

```rnc
attribute schemaversion { "8.5" }
```

而 Fedora 45 仓库里的描述文件（以及 ReiNAS 的）写的是 `7.4`。直接用
8.5 的 schema 校 7.4 的文件，会报一堆看起来致命的错：

```
line 33: Invalid sequence in interleave
line 33: Element image failed to validate content
```

**那是假错。** kiwi 自己在读描述文件之前先跑一条 XSLT 链
（`kiwi/xsl/master.xsl`，从 `convert74to75` 一路到 `convert84to85`），
把文件升级到 8.5 才校验（`kiwi/xml_description.py:92`）。

所以 `scripts/check-kiwi.py` 也必须先跑那条链。实测：

```bash
$ python3  # lxml
doc = etree.parse("kiwi/yojigen.kiwi")
xsl = etree.XSLT(etree.parse("kiwi/xsl/master.xsl"))
result = xsl(doc)                      # → schemaversion 变成 8.5
schema = etree.RelaxNG(etree.parse("kiwi/schema/kiwi.rng"))
schema.validate(result)                # → True
```

**判据**：如果你写了一个校验脚本，而它对着正确的文件报错，先怀疑校验器，
不要改文件。

---

## 二、元素的**顺序**是 schema 的一部分

7.4 → 8.5 的 XSLT 只做重命名和迁移，**不重排元素**。而 schema 里
`<image>` 的子元素是 `&` 连接的（interleave），但每一层内部有顺序：

```
<image>
  description → preferences+ → profiles* → users* → drivers*
  → strip* → repository* → containers* → packages* → extension?
```

`<type>` 内部：

```
bootloader → containerconfig → machine → oemconfig → size
→ systemdisk → partitions → vagrantconfig* → installmedia* → initrd*
```

**我踩了两次**（2026-12-03）：

1. 把 `<profiles>` 写在 `<preferences>` 之前 → `Invalid sequence in interleave`
2. 把 `<oemconfig>` 写在 `<size>` / `<systemdisk>` 之后 → `Extra element bootloader in interleave`

第二个尤其难读：报的是 `bootloader`，而错的是 `oemconfig` 的位置。
`schema.error_log` 只给行号，而它在 interleave 里指的是【整段的范围】。

**排错方法**：不要看报错里的元素名，去数那个 `<preferences>` 块里
子元素的顺序。把 `kiwi.rnc` 里 `k.type =` 那 12 行抄在旁边对。

---

## 三、`<packages>` 上不能有 `arch`，`<package>` 上必须有

```xml
<packages type="image" arch="x86_64">   <!-- ✗ RELAXNG_ERR_INVALIDATTR -->
  <package name="shim-x64" arch="x86_64"/>   <!-- ✓ -->
```

`arch` 是 `<package>` 的属性，`<packages>` 只认 `type` / `patternType` /
`profiles`。写错要等到 schema 校验才暴露，而那时已经跑了很久。

`scripts/check-kiwi.py` 的 `check_structure()` 会提前拦住。

---

## 四、包名必须**按架构**校验

这一条是我们比 ReiNAS 多做的一步，因为它踩过、我们也差点踩。

实测（2026-12-03，Fedora 45 的 Everything 索引）：

```
x86_64 有、aarch64 没有：microcode_ctl
aarch64 有、x86_64 没有：shim-aa64  grub2-efi-aa64
```

我们的 `yojigen.kiwi` 第一版把 `microcode_ctl` 写成不带 `arch` 的
—— 那会让 aarch64 构建直接报「包不存在」，而 x86_64 构建完全正常。
**一个只在另一台 runner 上才炸的错误。**

修法：

```xml
<package name="microcode_ctl" arch="x86_64"/>
```

判据在 `scripts/check-kiwi.py` 的 `check_packages_exist()`：不写 `arch`
的包**两种架构都必须有**。

---

## 五、`kiwi/` 根目录下只能有一个 `*.kiwi`

kiwi 找描述文件的方式是（`kiwi/utils/...`）：

```python
glob_match = description_directory + '/*.kiwi'
for kiwi_file in sorted(glob.iglob(glob_match)):
    config_file = kiwi_file
    break
```

**`sorted()` 取第一个。** 所以 `reinas.locked.kiwi` 排在 `reinas.kiwi`
前面（`l` < `r`），不指定 `--kiwi-file` 就静默用错文件。

ReiNAS 为版本锁定付出了这个代价（他们 `build.sh` 里 `--lock` 时
必须显式传 `--kiwi-file`）。我们这一版不做版本锁定，但这条要记住：
**以后加任何派生描述，都要放 `kiwi/` 外面或者显式传 `--kiwi-file`。**

`check-kiwi.py` 的 `check_overlay()` 会数那个目录里有几个 `.kiwi`。

---

## 六、`<packages type="delete">` 里的 `<file>` 是死配置

这一条 ReiNAS 标着「待验证」，我们替他们答了（读源码）。

```python
# kiwi/xml_state.py:763  get_system_files()
image_packages_sections = self.get_packages_sections(
    ['image', self.get_build_type_name()]      # ← 只有 image 和 oem
)
```

`<file>` 只从 `type="image"` 和 build type（`oem`）的段里读。
`type="delete"` 的段只被 `get_to_become_deleted_packages(force=True)` 消费，
而那个函数**只取包名**，喂给包管理器的 delete。

所以：

```xml
<packages type="delete">
  <file name="/etc/machine-id"/>     <!-- 读都不读 -->
</packages>
```

同理 `<strip type="delete">` 只在 `initrd_system != dracut` 时被
`baseStripKernel` 消费（`kiwi/config/functions.sh:520`），而 dracut 是默认值。

**要删文件就用 `config.sh` 或 `root/` overlay，不要指望这两个段。**

---

## 七、`<file>` 和 `root/` overlay 是两套东西

| | `root/` 目录 | `<file name="x" target="/etc/x"/>` |
|---|---|---|
| 作用 | 整棵树按路径**覆盖**进镜像 | 把描述目录里的**单个文件**搬到指定路径 |
| 适合 | 一批要改的文件（品牌、issue 字标） | 一个由构建脚本生成的文件（密码开关之类） |
| 相对路径基准 | `kiwi/root/` → 镜像的 `/` | 描述文件所在目录 |

我们两份都用：

```
kiwi/root/usr/lib/os-release    ← 品牌（覆盖 generic-release 的）
kiwi/root/etc/issue             ← 登录提示
```

ReiNAS 用 `<file>` 传 `root.conf`（由 `build.sh` 每次构建前生成，含明文
密码，所以不能入库）。

---

## 八、`config.sh` 在 `set -e` 下跑，每条都要兜底

```bash
# kiwi 用 set -e 跑 config.sh，一条失败 = 整个构建中止
systemctl enable sshd.service >/dev/null 2>&1 || true
```

而 chroot 里**没有运行中的 systemd**，所以 `systemctl enable` 可能返回非零。

不同类型的坑（ReiNAS 记过、我们也核过）：

| 命令 | 症状 | 处理 |
|---|---|---|
| `systemctl enable` | chroot 里非零 | `|| true` |
| `grub2-editenv` | `failed to get canonical path of 'overlay'`（拿不到真实块设备） | 直接写 1024 字节的 grubenv 块 |
| `dracut` | `No '/dev/log' or 'logger'` —— **是 warning，退出码 0** | 不用管 |
| 文件系统操作 | `Extended attributes not supported for target` —— fuse 的警告 | 不影响产物 |
| grub 安装 | `Running fallback setup for shim secure boot efi image` | **正常路径**，不是错误 |

---

## 九、`dracut-network` 漏了会怎样

`.raw` **能出**，而 `.install.iso` **失败**，报：

```
Module 'kiwi-dump' depends on module 'network', which can't be installed
```

因为 kiwi 生成 install ISO 的 initramfs 时用 `kiwi-dump` 模块，而它依赖
`network`。这一条 ReiNAS 的 `reinas.kiwi` 注释里写着，我们抄过来了。

**这类「一半产物成功一半失败」的坑最麻烦**：如果只看 `.raw` 出没出，
会以为构建是好的。

---

## 十、`patternType` 的两面

| 值 | 装什么 | 什么时候用 |
|---|---|---|
| `onlyRequired`（非默认） | 只装硬依赖 | Core / Generic / Server |
| `plusRecommended`（默认） | 硬依赖 + 推荐依赖 | Desktop（图形栈的字体/图标/schema 是真需要） |

ReiNAS 实测：`plusRecommended` 会把 qemu / gstreamer / pipewire / pacman
拖进来，**720 个包 vs 400 个**。

而我们的 Desktop 段故意用 `plusRecommended` —— 那是唯一一处放宽，
`check-kiwi.py` 会对没设 `onlyRequired` 的 `type="image"` 段打提示（不报错）。

---

## 十一、`$releasever` 不是从 `system-release(releasever)` 来的

见 `0030` 第三节，那里有完整的三组对照实验。这里只留结论和判据：

```bash
# 判据：看它拼出来的 metalink URL，不要看 os-release
dnf repoinfo updates 2>&1 | grep Metalink
# ✓ https://mirrors.fedoraproject.org/metalink?repo=updates-released-f45&...
# ✗ https://mirrors.fedoraproject.org/metalink?repo=updates-released-f$releasever&...  → 404

# 真正起作用的 provide
rpm -q --whatprovides "system-release(45)"      # → generic-release-45-0.4
rpm -q --whatprovides "system-release(releasever)"  # → 从来没有人提供它
```

`generic-release` 装完之后：

```bash
$ dnf -y install --allowerasing generic-release
$ grep VERSION_ID /usr/lib/os-release
VERSION_ID=45
$ rpm --eval '%{fedora} %{dist}'
45 .fc45
```

⚠️ `generic-release` 和 `fedora-release-*` **冲突**，dnf 会自动替换。
要确认最终镜像里没有残留。
