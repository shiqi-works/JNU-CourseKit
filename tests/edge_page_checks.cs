// Offline only. Compile together with EdgePage.cs using /main:EdgePageChecks.
using System;

internal static class EdgePageChecks
{
    static int count;
    static void Check(string url, string expected, params string[] labels)
    {
        string site = EdgePage.Site(url);
        string actual = EdgePage.Decide(site, delegate(int i) {
            if (site != "login" && site != "course") throw new Exception("Outside school scope");
            if (site == "login" && i != 0) throw new Exception("Login page content queried");
            foreach (string name in labels)
                if (Array.IndexOf(EdgePage.Markers[i], name) >= 0) return true;
            return false;
        });
        count++;
        if (actual != expected) throw new Exception("Offline case " + count + " failed: " + actual);
    }
    static void BrowserError(string url, string tab, bool selected, string expected)
    {
        bool match = selected && Array.IndexOf(EdgePage.SchoolTabs, tab) >= 0;
        string actual = EdgePage.Decide(EdgePage.Site(url), null, match);
        if (actual != expected) throw new Exception("Invalid tab classification");
        count++;
    }
    public static void Main()
    {
        const string home = "https://jwxk.jnu.edu.cn/";
        Check(home, "course", "暨南大学本科选课系统");
        Check(home, "course", "选课");
        Check(home, "course", "cvStageModeName","stateMsg");
        Check(home, "signed_in", "cvStageModeName", "cvCourseSelectionStrategy", "stateMsg");
        Check(home, "network", "cvStageModeName", "cvCourseSelectionStrategy", "stateMsg", "502 Bad Gateway");
        Check(home, "login", "cvStageModeName", "cvCourseSelectionStrategy", "stateMsg", "登录");
        Check(home+"xsxkapp/sys/xsxkapp/*default/grablessons.do", "signed_in", "方案内课程", "已选课程");
        Check(home, "login", "方案内课程", "已选课程", "请登录");
        Check(home, "course", "方案内课程");
        Check(home, "network", "ERR_NETWORK_CHANGED");
        Check(home, "course", "退出登录");
        Check(home, "course", "已选课程");
        Check(home, "course", "如何退出登录", "选课");
        Check(home, "signed_in", "退出登录", "选课");
        Check(home, "signed_in", "已选课程", "选课中心");
        Check(home, "signed_in", "已选课程", "退出登录", "我的课表");
        Check(home, "login", "已选课程", "选课中心", "请登录");
        Check(home, "network", "退出登录", "选课", "502 Bad Gateway");
        Check("https://auth4.jnu.edu.cn/cas", "login", "退出登录", "选课");
        Check("https://icas.jnu.edu.cn/", "network", "ERR_CONNECTION_CLOSED");
        Check("HTTPS://JWXK.JNU.EDU.CN:443/#x", "signed_in", "已选课程", "进入选课");
        Check("https://jwxk.jnu.edu.cn?x=foo", "course");
        foreach (string outside in new [] {
            "https://jwxk.jnu.edu.cn@other.invalid/", "https://jwxk.jnu.edu.cn.evil.invalid",
            "http://jwxk.jnu.edu.cn/", "https://xjwxk.jnu.edu.cn/", "https://jwxk.jnu.edu.cn:8443",
            "https://jwxk.jnu.edu.cn\\@other.invalid/", "https://www.jnu.edu.cn/", "about:blank",
            "https://other.invalid/?next=https://jwxk.jnu.edu.cn/"
        }) Check(outside, "other", "已选课程", "选课", "ERR_CONNECTION_CLOSED");
        Check(null, "unknown");
        Check("chrome-error://chromewebdata/", "unknown", "502 Bad Gateway");
        BrowserError("chrome-error://chromewebdata/", "auth4.jnu.edu.cn", true, "network");
        BrowserError("edge-error://edgewebdata/", "jwxk.jnu.edu.cn", true, "network");
        BrowserError("chrome-error://chromewebdata/", "icas.jnu.edu.cn", true, "network");
        BrowserError("chrome-error://chromewebdata/", "icas.jnu.edu.cn", false, "unknown");
        BrowserError("chrome-error://chromewebdata/", "icas.jnu.edu.cn.example", true, "unknown");
        BrowserError("https://outside.invalid", "jwxk.jnu.edu.cn", true, "other");
        Console.WriteLine("Passed {0} offline cases", count);
    }
}
