"""kiwi 描述检查器自己的测试。

判据：检查器【能失败】才算检查器。所以每条断言都用一个故意写坏的输入
去撞它 —— 只测「好输入通过」等于没测。
"""
import importlib.util
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "check_kiwi", ROOT / "scripts" / "check-kiwi.py"
)
ck = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ck)


MINIMAL = """<?xml version="1.0"?>
<image schemaversion="7.4" name="t">
  <description type="system"><author>a</author><contact>b</contact><specification>c</specification></description>
  <preferences><version>0.1.0</version><packagemanager>dnf5</packagemanager>
    <locale>en_US</locale><release-version>45</release-version></preferences>
  <profiles><profile name="Core" description="x"/></profiles>
  <packages type="bootstrap"><package name="filesystem"/></packages>
</image>
"""


class Test检查器(unittest.TestCase):
    def _run(self, text, extra_files=None):
        d = Path(tempfile.mkdtemp())
        (d / "config.sh").write_text("#!/bin/bash\n", encoding="utf-8")
        for name, content in (extra_files or {}).items():
            (d / name).write_text(content, encoding="utf-8")
        p = d / "t.kiwi"
        p.write_text(text, encoding="utf-8")

        errs = []
        ck.check_comments(p, text, errs)
        ck.check_ampersand(p, text, errs)
        try:
            root = ET.fromstring(text)
        except ET.ParseError as e:
            return errs + [str(e)]
        ck.check_structure(p, root, errs)
        ck.check_profile_refs(p, root, errs)
        ck.check_overlay(p, errs)
        return errs

    def test_好输入通过(self):
        self.assertEqual(self._run(MINIMAL), [])

    def test_注释里的连续减号被抓住(self):
        bad = MINIMAL.replace("<profiles>", "<!-- 用 --allowerasing --><profiles>")
        self.assertTrue(any("连续减号" in e for e in self._run(bad)))

    def test_未转义的_and_被抓住(self):
        bad = MINIMAL.replace(
            "</image>",
            '<repository type="rpm-md">'
            '<source path="https://x/?a=1&b=2"/></repository></image>',
        )
        self.assertTrue(any("未转义" in e for e in self._run(bad)))

    def test_locale_带后缀被抓住(self):
        bad = MINIMAL.replace("<locale>en_US</locale>", "<locale>en_US.UTF-8</locale>")
        self.assertTrue(any(".UTF-8" in e for e in self._run(bad)))

    def test_packages_上的_arch_属性被抓住(self):
        bad = MINIMAL.replace(
            '<packages type="bootstrap">', '<packages type="bootstrap" arch="x86_64">'
        )
        self.assertTrue(any("arch" in e and "packages" in e for e in self._run(bad)))

    def test_requires_指向未定义_profile_被抓住(self):
        bad = MINIMAL.replace(
            '<profile name="Core" description="x"/>',
            '<profile name="Core" description="x"/>'
            '<profile name="S" description="y"><requires profile="Nope"/></profile>',
        )
        self.assertTrue(any("Nope" in e for e in self._run(bad)))

    def test_packages_引用未定义_profile_被抓住(self):
        bad = MINIMAL.replace(
            '<packages type="bootstrap">',
            '<packages type="image" profiles="Ghost"><package name="x"/></packages>'
            '<packages type="bootstrap">',
        )
        self.assertTrue(any("Ghost" in e for e in self._run(bad)))

    def test_全局_timezone_缺_tzdata_被抓住(self):
        """2026-12-03 第三次构建真的炸在这里（run 47042087672）。"""
        bad = MINIMAL.replace(
            '<locale>en_US</locale>',
            '<locale>en_US</locale><timezone>Asia/Shanghai</timezone>',
        )
        errs = []
        root = ET.fromstring(bad)
        ck.check_global_preferences_deps(Path("/x.kiwi"), root, errs)
        self.assertTrue(any("tzdata" in e for e in errs),
                        f"应当报 tzdata 缺失，实际：{errs}")

    def test_全局_timezone_有_tzdata_就通过(self):
        good = MINIMAL.replace(
            '<locale>en_US</locale>',
            '<locale>en_US</locale><timezone>Asia/Shanghai</timezone>',
        ).replace(
            '<packages type="bootstrap"><package name="filesystem"/></packages>',
            '<packages type="bootstrap"><package name="filesystem"/>'
            '<package name="tzdata"/><package name="glibc-langpack-en"/></packages>',
        )
        errs = []
        ck.check_global_preferences_deps(Path("/x.kiwi"), ET.fromstring(good), errs)
        self.assertEqual(errs, [])

    def test_全局_keytable_缺_kbd_被抓住(self):
        bad = MINIMAL.replace(
            '<locale>en_US</locale>',
            '<locale>en_US</locale><keytable>us</keytable>',
        )
        errs = []
        ck.check_global_preferences_deps(Path("/x.kiwi"), ET.fromstring(bad), errs)
        self.assertTrue(any("kbd" in e for e in errs), f"实际：{errs}")

    def test_两个_kiwi_文件被抓住(self):
        d = Path(tempfile.mkdtemp())
        (d / "config.sh").write_text("", encoding="utf-8")
        (d / "a.kiwi").write_text(MINIMAL, encoding="utf-8")
        (d / "b.kiwi").write_text(MINIMAL, encoding="utf-8")
        errs = []
        ck.check_overlay(d / "a.kiwi", errs)
        self.assertTrue(any("静默用错" in e for e in errs))

    def test_缺_config_sh_被抓住(self):
        d = Path(tempfile.mkdtemp())
        (d / "a.kiwi").write_text(MINIMAL, encoding="utf-8")
        errs = []
        ck.check_overlay(d / "a.kiwi", errs)
        self.assertTrue(any("config.sh" in e for e in errs))


if __name__ == "__main__":
    unittest.main()
