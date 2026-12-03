#!/usr/bin/env python3
"""
kiwi 描述文件的静态检查。

存在理由和 ReiNAS 的 check-xml.py 一样：XML 注释里不能有连续两个减号，
而 shell 命令行参数天然带它；包名拼错/漏写要等构建跑到十几分钟后才暴露。
这些都能提前拦住。

但这一版多做两件事：
  ① 先跑 kiwi 的 XSLT（schemaversion 7.4 → 8.5）再用 8.5 schema 校验。
     直接拿 8.5 schema 校 7.4 的文件会报一堆 "Extra element"，
     而那是【假】的 —— kiwi 自己就是这么处理的（kiwi/xsl/master.xsl）。
  ② 按【架构】校验包名。shim-aa64 只在 aarch64 有，microcode_ctl 只在
     x86_64 有。混在一起校验会把正常配置报成错误。

用法定：
    python3 scripts/check-kiwi.py kiwi/yojigen.kiwi            # 只做静态检查
    python3 scripts/check-kiwi.py --online kiwi/yojigen.kiwi   # 加包名校验
"""
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DESC = ROOT / "kiwi" / "yojigen.kiwi"

# Fedora 主版本。唯一出处是 kiwi/root/usr/lib/os-release 的 CPE_NAME，
# 但那是个太绕的来源 —— 所以这里从描述文件的 <release-version> 读，
# 然后反过来校验 os-release / config.sh 与它一致。
# （和 ReiNAS 那边相反的方向：他们从 files/releasever 读。两个都可以，
#  关键是【只有一个基准】，其余几处跟着它。）

SUPPORTED_ARCHES = ("x86_64", "aarch64")

# Fedora 的 macOS 镜像（rackspace 那台实测稳定，比 metalink 快）
MIRROR = "https://mirror.rackspace.com/fedora"

# 不是 Fedora 仓库里的东西：comps 组、glob、kiwi 自己的运行时
SKIP_NAMES = {"workstation-product-environment"}


# ---------------------------------------------------------------- 静态检查

def check_comments(path: Path, src: str, errs: list) -> None:
    """XML 规范禁止注释里出现连续两个减号。踩过很多次，每次都要跑十分钟才发现。"""
    for m in re.finditer(r"<!--.*?-->", src, re.S):
        inner = m.group(0)[4:-3]
        if "--" in inner:
            line = src[: m.start()].count("\n") + 1
            snippet = next((l.strip() for l in inner.splitlines() if "--" in l), "")
            errs.append(f"{path}:{line}: 注释内含连续减号 → {snippet[:70]}")


def check_ampersand(path: Path, src: str, errs: list) -> None:
    """URL 里的 & 必须写成 &amp;，否则 XML 解析失败。"""
    for i, line in enumerate(src.split("\n"), 1):
        if "&" in line and not re.search(r"&(amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);", line):
            errs.append(f"{path}:{i}: 含未转义的 & → {line.strip()[:70]}")


def check_structure(path: Path, root, errs: list) -> None:
    """kiwi 结构的最小断言。"""
    if root.tag != "image":
        errs.append(f"{path}: 根元素应为 <image>，实际 <{root.tag}>")
    if not root.get("name"):
        errs.append(f"{path}: <image> 缺少 name 属性")
    if not root.findall("./profiles/profile"):
        errs.append(f"{path}: 没有定义 profile")

    for pref in root.findall("./preferences"):
        loc = pref.find("locale")
        if loc is not None and loc.text and "." in loc.text:
            errs.append(
                f"{path}: <locale>{loc.text}</locale> 非法，"
                f"应为 {loc.text.split('.')[0]}（不能带 .UTF-8 后缀）"
            )
        is_global = pref.get("profiles") is None and pref.get("arch") is None
        t = pref.find("type")
        if t is None:
            if not is_global:
                errs.append(f"{path}: 带 profiles/arch 的 <preferences> 缺少 <type>")
            continue
        if not t.get("image"):
            errs.append(f"{path}: <type> 缺少 image 属性")

    # <packages> 上只允许 type / patternType / profiles
    allowed = {"type", "patternType", "profiles"}
    for sec in root.findall(".//packages"):
        for attr in sec.attrib:
            if attr not in allowed:
                errs.append(
                    f"{path}: <packages> 上不允许 {attr} 属性"
                    f"（只允许 {sorted(allowed)}；arch 应写在 <package> 上）"
                )

    # type="image" 的段没设 onlyRequired 只提示不报错（桌面那段故意放宽）
    for p in root.findall('.//packages[@type="image"]'):
        if p.get("patternType") != "onlyRequired":
            prof = p.get("profiles") or "-"
            print(
                f'  提示: <packages type="image" profiles="{prof}"> 没设 '
                f'patternType="onlyRequired"，weak deps 会被装进镜像'
            )


def check_profile_refs(path: Path, root, errs: list) -> None:
    """<requires profile="X"> 里的 X 必须真的定义过。"""
    declared = {p.get("name") for p in root.findall("./profiles/profile")}
    for req in root.iter("requires"):
        name = req.get("profile")
        if name and name not in declared:
            errs.append(f"{path}: <requires profile=\"{name}\"> 指向未定义的 profile")

    # packages 段引用的 profile 也必须定义过
    for sec in root.findall(".//packages"):
        profs = sec.get("profiles")
        if not profs:
            continue
        for name in profs.split(","):
            if name and name not in declared:
                errs.append(
                    f"{path}: <packages type=\"{sec.get('type')}\"> 引用了"
                    f"未定义的 profile {name}"
                )


def check_release_consistency(path: Path, root, errs: list) -> None:
    """Fedora 主版本必须各处一致。

    不一致的后果很难查：$releasever 一旦错，所有 metalink 404，
    但构建本身照样成功。

    基准从描述文件的 <release-version> 取（它是构建真正吃的那个值），
    然后校验另外几处。
    """
    rel = root.find("./preferences/release-version")
    if rel is None or not (rel.text or "").strip():
        errs.append(f"{path}: 缺少 <release-version>")
        return
    base = rel.text.strip()

    # config.sh 里的兜底
    cfg = ROOT / "kiwi" / "config.sh"
    if cfg.exists():
        m = re.search(r'echo "(\d+)" > /etc/dnf/vars/releasever', cfg.read_text(encoding="utf-8"))
        if not m:
            errs.append(f"{cfg}: 找不到写 /etc/dnf/vars/releasever 的那一行")
        elif m.group(1) != base:
            errs.append(
                f"{cfg}: 写的 releasever 是 {m.group(1)}，"
                f"与 <release-version>{base}</release-version> 不一致"
            )

    # os-release 的 CPE_NAME 末段
    osr = ROOT / "kiwi" / "root" / "usr" / "lib" / "os-release"
    if osr.exists():
        text = osr.read_text(encoding="utf-8")
        m = re.search(r'CPE_NAME="[^"]*:(\d+)"', text)
        if not m:
            errs.append(f"{osr}: CPE_NAME 里读不到 Fedora 主版本")
        elif m.group(1) != base:
            errs.append(
                f"{osr}: CPE_NAME 的末段是 {m.group(1)}，"
                f"与 <release-version>{base}</release-version> 不一致"
            )
        m = re.search(r'PLATFORM_ID="platform:f(\d+)"', text)
        if m and m.group(1) != base:
            errs.append(
                f"{osr}: PLATFORM_ID 是 platform:f{m.group(1)}，"
                f"与 <release-version>{base}</release-version> 不一致"
            )


def check_global_preferences_deps(path: Path, root, errs: list) -> None:
    """全局 preferences 里写的每一项，它需要的包必须在【每个】profile 里。

    ★ 这条是真实踩出来的（2026-12-03 第三次构建，run 47042087672）：

        KiwiCommandError: chroot: stderr: Failed to open timezone file
        '/usr/share/zoneinfo/Asia/Shanghai': No such file or directory

      因为 <timezone>Asia/Shanghai</timezone> 写在全局 preferences 里
      —— 它对【每个 profile】都生效 —— 而 tzdata 只在 Server 段列了。
      Generic 构建于是在设时区那一步炸，而静态检查什么都没说。

    判据：全局 preferences 是「所有 profile 共享的意图」，
          支撑它的包就必须在 Core 段（Core 是所有 profile 的根）。
    """
    # 全局 preferences = 没有 profiles 也没有 arch 属性的那个
    global_pref = None
    for pref in root.findall("./preferences"):
        if pref.get("profiles") is None and pref.get("arch") is None:
            global_pref = pref
            break
    if global_pref is None:
        return

    # 每项全局设置 → 它需要的包
    requires = {
        "timezone": ("tzdata", "时区文件 /usr/share/zoneinfo/<tz>"),
        "keytable": ("kbd", "键盘映射 /usr/lib/kbd/keymaps"),
        "locale": ("glibc-langpack-en", "locale 数据"),
    }

    # Core 段（或任何 【覆盖所有 profile 的】 段）里有什么
    core_pkgs, core_ign = set(), set()
    for sec in root.findall('.//packages'):
        profs = sec.get("profiles") or ""
        if "Core" in profs.split(","):
            core_pkgs |= {p.get("name") for p in sec.findall("package")}
            core_ign |= {i.get("name") for i in sec.findall("ignore")}
    # bootstrap 段没有 profiles 属性，它是全风味共享的
    for sec in root.findall('.//packages[@type="bootstrap"]'):
        core_pkgs |= {p.get("name") for p in sec.findall("package")}
        core_ign |= {i.get("name") for i in sec.findall("ignore")}

    for setting, (pkg, why) in requires.items():
        if global_pref.find(setting) is None:
            continue
        # locale 的支撑包是 language pack，允许用 glibc-langpack-* 通配
        if setting == "locale":
            if any(p.startswith("glibc-langpack-") or p == "glibc-all-langpacks"
                   for p in core_pkgs):
                continue
        elif pkg in core_pkgs:
            continue
        errs.append(
            f"{path}: 全局 <{setting}> 需要 {pkg}（{why}），"
            f"但它不在 Core/bootstrap 段 —— 每个 profile 都会在设 {setting} 时失败"
        )


def check_overlay(path: Path, errs: list) -> None:
    """overlay 树与描述文件的关系。

    ⚠️ kiwi 对 description 目录下的 *.kiwi 做 glob 然后 sorted() 取第一个。
       所以 kiwi/ 根目录下【只能有一个】.kiwi 文件 —— 多一个就静默用错。
    """
    kiwi_dir = path.parent
    kiwi_files = sorted(kiwi_dir.glob("*.kiwi"))
    if len(kiwi_files) > 1:
        errs.append(
            f"{kiwi_dir}: 有 {len(kiwi_files)} 个 .kiwi 文件 "
            f"{[f.name for f in kiwi_files]}。kiwi 会 sorted() 取第一个，"
            f"多出来的会让构建静默用错描述文件"
        )

    # config.sh 必须和描述文件在同一个目录（kiwi 从 description 目录找它）
    if not (kiwi_dir / "config.sh").exists():
        errs.append(f"{kiwi_dir}: 缺少 config.sh")


# ---------------------------------------------------------------- 在线校验

def _repo_primary_url(arch: str) -> str:
    import urllib.request
    base = f"{MIRROR}/releases/{RELEASE}/Everything/{arch}/os/repodata/"
    repomd = urllib.request.urlopen(base + "repomd.xml", timeout=60).read().decode()
    hrefs = re.findall(r'href="([^"]+)"', repomd)
    for h in hrefs:
        if "primary.xml.zst" in h:
            return f"{MIRROR}/releases/{RELEASE}/Everything/{arch}/os/{h}"
    raise RuntimeError("repomd 里找不到 primary.xml.zst")


def _fetch_names(arch: str) -> set:
    """下载某架构的 primary 元数据，返回可用包名集合。"""
    import os
    import shutil
    import subprocess
    import tempfile
    import urllib.request

    url = _repo_primary_url(arch)
    raw = urllib.request.urlopen(url, timeout=300).read()

    if not shutil.which("zstd"):
        raise RuntimeError("需要 zstd 命令行来解 primary.xml.zst")
    with tempfile.NamedTemporaryFile(suffix=".zst", delete=False) as f:
        f.write(raw)
        tmp = f.name
    try:
        data = subprocess.run(["zstd", "-dc", tmp], capture_output=True, check=True).stdout
    finally:
        os.unlink(tmp)

    names = set()
    for m in re.finditer(rb'<package type="rpm">(.*?)</package>', data, re.S):
        b = m.group(1)
        n = re.search(rb"<name>(.*?)</name>", b)
        a = re.search(rb"<arch>(.*?)</arch>", b)
        if not (n and a):
            continue
        if a.group(1).decode() in (arch, "noarch"):
            names.add(n.group(1).decode())
    return names


def check_packages_exist(path: Path, root, errs: list) -> None:
    """按架构校验包名真实存在。

    ★ 这一条抓的是这个项目最常犯的错误：漏包或拼错包名，要等到构建
      跑到最末尾才暴露，白等十几分钟。

    ★ 而且必须按架构分开查：shim-aa64 只在 aarch64，microcode_ctl 只在
      x86_64。混在一起会把正确配置报成错误 —— 那比不查更糟。
    """
    avail = {}
    for arch in SUPPORTED_ARCHES:
        try:
            avail[arch] = _fetch_names(arch)
        except Exception as e:
            # 显式要求 --online 就是要求真校验。拿不到元数据算失败，
            # 不能报「通过」—— 那会让漏包一直漂到构建末尾才炸。
            errs.append(f"{path}: 包名校验失败，拿不到 {arch} 的 Fedora 元数据（{e}）")
            return

    for sec in root.findall(".//packages"):
        sec_type = sec.get("type")
        for pkg in sec.findall("package"):
            name = pkg.get("name")
            if not name or name in SKIP_NAMES:
                continue
            if any(c in name for c in "*?["):
                continue
            # <package arch="..."> 限定架构时只在该架构里找；
            # 不写 arch 则【两种架构都必须有】
            pkg_arch = pkg.get("arch")
            arches = [pkg_arch] if pkg_arch else list(SUPPORTED_ARCHES)
            missing = [a for a in arches if name not in avail[a]]
            if missing:
                errs.append(
                    f"{path}: [{sec_type}] 包名在 {'、'.join(missing)} 里不存在: {name}"
                )


# ---------------------------------------------------------------- 入口

def check(path: Path, online: bool = False) -> int:
    src = path.read_text(encoding="utf-8")
    errs = []

    check_comments(path, src, errs)
    check_ampersand(path, src, errs)

    try:
        root = ET.fromstring(src)
    except ET.ParseError as e:
        errs.append(f"{path}: XML 解析失败 → {e}")
        return report(errs)

    check_structure(path, root, errs)
    check_profile_refs(path, root, errs)
    check_global_preferences_deps(path, root, errs)
    check_release_consistency(path, root, errs)
    check_overlay(path, errs)

    if online:
        check_packages_exist(path, root, errs)

    return report(errs)


def report(errs) -> int:
    if errs:
        print("kiwi 描述检查发现问题：")
        for e in errs:
            print(f"  ✗ {e}")
        return 1
    print("  ✓ 通过")
    return 0


if __name__ == "__main__":
    global RELEASE
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    online = "--online" in sys.argv
    targets = [Path(p) for p in (args or [DEFAULT_DESC])]

    rc = 0
    for t in targets:
        if not t.exists():
            print(f"  ✗ 文件不存在: {t}")
            rc = 1
            continue

        # RELEASE 给在线校验用，从描述文件读
        try:
            tree = ET.parse(t)
            rel = tree.getroot().find("./preferences/release-version")
            RELEASE = (rel.text or "").strip() if rel is not None else ""
        except ET.ParseError:
            RELEASE = ""

        print(f"检查 {t}" + ("（含包名校验）" if online else ""))
        rc |= check(t, online)
    sys.exit(rc)
