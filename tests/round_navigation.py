"""Exercise the round picker in an offline Edge profile with local HTML only."""
from html import escape
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "vendor"), str(ROOT / "_deps")]
from playwright.sync_api import sync_playwright


HOME = "https://jwxk.jnu.edu.cn/"
MAJOR = "石牌、深圳、珠海校区第一阶段（专业课选课轮次）"
GENERAL = "石牌、深圳、珠海校区第一阶段（通选课预选课轮次）"
LATER = "第二阶段（退补改选课轮次）"
ROWS = (("B1", GENERAL, False), ("B2", MAJOR, False))


class RoundNavigation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.script = (ROOT / "round_navigation.js").read_text(encoding="utf-8")
        profile = cls.enterClassContext(TemporaryDirectory(prefix="CourseKit-RoundTest-"))
        pw = cls.enterClassContext(sync_playwright())
        context = pw.chromium.launch_persistent_context(
            profile, channel="msedge", headless=True, chromium_sandbox=True,
            service_workers="block", offline=True, timeout=15000,
            args=["--disable-background-networking", "--host-resolver-rules=MAP * ~NOTFOUND"],
        )
        cls.addClassCleanup(context.close)
        cls.page = context.new_page()
        cls.page.set_default_timeout(5000)
        context.route("**/*", lambda route: route.abort())

    def load(self, *, url=HOME, rows=ROWS, extra="", title=MAJOR, start="开始选课"):
        choices = "".join(
            f'<tr><td><input type="radio" name="electiveBatchSelect" id="r{i}" '
            f'value="{escape(code)}" {"disabled" if disabled else ""}></td>'
            f'<td>{escape(name)}</td><td>进行中</td></tr>'
            for i, (code, name, disabled) in enumerate(rows)
        )
        html = f"""<!doctype html><meta charset="utf-8">
            {extra}
            <div class="modal" role="dialog" id="picker">
              <h3>理论课选课轮次</h3><table>{choices}</table>
              <button id="confirm">确认</button>
            </div>
            <button id="courseBtn" title="{escape(title)}" hidden>{escape(start)}</button>
            <button id="submitCourse">选课</button>
            <button id="dropCourse">退选</button>
            <button id="volunteer">提交志愿</button>
            <script>
              window.events = [];
              document.addEventListener('click', e => events.push(e.target.id), true);
              document.getElementById('confirm').onclick = () => {{
                document.getElementById('picker').remove();
                document.getElementById('courseBtn').hidden = false;
              }};
            </script>"""
        self.unexpected_requests = []

        def serve(route):
            request = route.request
            if request.url == url and request.method == "GET" and request.is_navigation_request():
                route.fulfill(status=200, content_type="text/html; charset=utf-8", body=html)
            else:
                self.unexpected_requests.append(request.method)
                route.abort()

        self.page.unroute("**/*")
        self.page.route("**/*", serve)
        self.page.goto(url)

    def advance(self, step="pending", code="B2", name=MAJOR):
        return self.page.evaluate(self.script, dict(step=step, code=code, name=name))

    def check_clicks(self, *expected):
        self.assertEqual(self.page.evaluate("window.events"), list(expected))
        self.assertEqual(self.unexpected_requests, [])

    def choose(self):
        self.assertEqual(self.advance(), "selected")
        self.check_clicks("r1")
        self.assertTrue(self.page.locator("#r1").is_checked())
        self.assertEqual(self.advance("selected"), "confirmed")
        self.check_clicks("r1", "confirm")

    def test_restore_last_round_once_without_submitting(self):
        self.load()
        self.choose()
        self.assertEqual(self.advance("confirmed"), "entering")
        self.check_clicks("r1", "confirm", "courseBtn")
        self.advance("entering")
        self.check_clicks("r1", "confirm", "courseBtn")

    def test_no_guessing_or_disabled_round(self):
        for rows in (
            (("X", MAJOR, False), ("Y", MAJOR, False)),
            (("B1", GENERAL, False), ("B3", MAJOR + "补选", False)),
            (("B1", GENERAL, False), ("B2", MAJOR, True)),
            (("B1", GENERAL, False), ("a" * 32, MAJOR, False)),
        ):
            with self.subTest(rows=rows):
                self.load(rows=rows)
                self.advance()
                self.check_clicks()

    def test_respect_changed_selection_and_other_confirmation(self):
        self.load()
        self.assertEqual(self.advance(), "selected")
        self.page.locator("#r0").check()
        self.advance("selected")
        self.check_clicks("r1", "r0")
        self.load(extra='<button id="otherConfirm">确认</button>')
        self.advance()
        self.check_clicks()

    def test_login_and_other_pages_are_untouched(self):
        for config in (
            dict(extra='<input type="password"><button id="login">登录</button>'),
            dict(url="https://jwxk.jnu.edu.cn.example.test/"),
            dict(url=HOME + "xsxkapp/sys/xsxkapp/*default/grablessons.do"),
            dict(url=HOME + "other"),
        ):
            with self.subTest(config=config):
                self.load(**config)
                self.advance()
                self.check_clicks()

    def test_start_must_match_round_and_action(self):
        for config in (dict(title=GENERAL), dict(start="提交选课")):
            with self.subTest(config=config):
                self.load(**config)
                self.choose()
                self.advance("confirmed")
                self.check_clicks("r1", "confirm")

    def later(self, rows=None, **fields):
        self.load(rows=rows or (*ROWS, ("D", LATER, False)), title=LATER)
        self.page.evaluate("""fields => {
            sessionStorage.clear()
            Date.now=()=>Date.parse('2027-01-04T10:00:00+08:00')
            for(const el of document.querySelectorAll('input[type=radio]')) {
              el.dataset.value=JSON.stringify({code:el.value,name:el.closest('tr').cells[1].innerText,
                  typeCode:'02',canSelect:'1',campus:'1',displayXGXK:'1',
                  beginTime:'2027-01-04 10:00:00',endTime:'2027-01-08 10:00:00',...fields})
            }
        }""", fields)

    def test_only_unique_open_stage_two_overrides_the_first_round(self):
        self.later()
        start = dict(stage2=True, step="pending")
        self.assertEqual(self.page.evaluate(self.script, start), dict(step="selected", name=LATER, code="D"))
        self.check_clicks("r2")
        selected = dict(stage2=True, step="selected", name=LATER, code="D")
        self.assertEqual(self.page.evaluate(self.script, selected), "confirmed")
        self.assertEqual(self.page.evaluate(self.script, dict(selected, step="confirmed")), "entering")
        self.check_clicks("r2", "confirm", "courseBtn")

    def test_stage_two_hidden_ineligible_or_ambiguous(self):
        for cfg in [dict(rows=ROWS),dict(rows=(("A",LATER,False),("B",LATER,False))),
                    dict(rows=(("A",LATER,True),)),dict(rows=(("A","番禺校区"+LATER,False),)),
                    dict(rows=(("A",LATER+"预选",False),)),dict(typeCode="01"),dict(campus="2"),
                    dict(beginTime="2027-01-04 10:00:01"),dict(endTime="2027-01-04 10:00:00"),
                    dict(canSelect="0"),dict(displayXGXK="0"),dict(needConfirm="1")]:
            with self.subTest(cfg=cfg):
                self.later(**cfg)
                self.assertEqual(self.page.evaluate(self.script,dict(stage2=True,step="pending")), "manual")
                self.check_clicks()

    def test_stage_two_single_direct_start_is_strict(self):
        self.later(rows=(("Z",LATER,False),))
        self.page.evaluate("""() => {
            sessionStorage.currentBatch=document.querySelector('#r0').dataset.value
            document.querySelector('#picker').remove()
            document.querySelector('#courseBtn').hidden=false
        }""")
        self.assertEqual(self.page.evaluate(self.script,dict(stage2=True,step="pending")),
                         dict(step="entering", name=LATER, code="Z"))
        self.check_clicks("courseBtn")

    def test_stage_two_single_start_rejects_stale_school_batch(self):
        self.later(rows=(("Z",LATER,False),))
        self.page.evaluate("""() => {
            const current = JSON.parse(document.querySelector('#r0').dataset.value)
            sessionStorage.currentBatch = JSON.stringify(current)
            sessionStorage.studentInfo = JSON.stringify({electiveBatchList: [{...current,code:'REPLACED'}]})
            document.querySelector('#picker').remove()
            document.querySelector('#courseBtn').hidden=false
        }""")
        self.assertEqual(self.page.evaluate(self.script,dict(stage2=True,step="pending")), "manual")
        self.check_clicks()

    def test_stage_two_visible_dates_and_cancel_after_selection_changes(self):
        self.later()
        self.page.evaluate("""() => {
            const radio = document.querySelector('#r2')
            radio.removeAttribute('data-value')
            const row=radio.closest('tr')
            row.insertCell().innerText='2027-01-04 10:00:00'
            row.insertCell().innerText='2027-01-08 10:00:00'
        }""")
        selection=self.page.evaluate(self.script,dict(stage2=True,step="pending"))
        self.assertEqual(selection, dict(step="selected",name=LATER,code="D"))
        self.page.evaluate("document.querySelector('#r2').value='OTHER'")
        self.assertEqual(self.page.evaluate(self.script,dict(selection,stage2=True)), "manual")
        self.check_clicks("r2")


if __name__ == "__main__":
    unittest.main(verbosity=2)
