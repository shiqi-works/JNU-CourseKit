// A foreground page hint only. Never use this result to authorize an operation.
using System;
using System.Diagnostics;
using System.Runtime.InteropServices;
using System.Threading;
using System.Windows.Automation;

internal static class EdgePage
{
    [DllImport("user32.dll")] static extern IntPtr GetForegroundWindow();
    [DllImport("user32.dll")] static extern uint GetWindowThreadProcessId(IntPtr h, out uint id);

    internal static readonly string[] SchoolTabs = {
        "jwxk.jnu.edu.cn", "auth4.jnu.edu.cn", "icas.jnu.edu.cn"
    };

    // Exact UIA names, never page text, edit values or the browser address bar.
    internal static readonly string[][] Markers = {
        new [] { "502 Bad Gateway", "503 Service Unavailable", "503 Service Temporarily Unavailable",
            "504 Gateway Timeout", "504 Gateway Time-out", "HTTP ERROR 502", "HTTP ERROR 503",
            "HTTP ERROR 504", "ERR_CONNECTION_CLOSED", "ERR_NETWORK_CHANGED", "ERR_CONNECTION_RESET", "ERR_TIMED_OUT",
            "ERR_CONNECTION_TIMED_OUT", "ERR_NAME_NOT_RESOLVED", "ERR_PROXY_CONNECTION_FAILED",
            "ERR_TUNNEL_CONNECTION_FAILED", "无法访问此网站", "无法访问此页面", "嗯… 无法访问此页面" },
        new [] { "退出登录", "退出系统", "安全退出", "注销登录", "退出登陆", "退出" },
        new [] { "已选课程", "我的已选课程", "已选课程列表", "已选课程查询", "已选教学班", "已选课表" },
        new [] { "选课", "进入选课", "开始选课", "选课中心", "自主选课", "选课操作", "主修选课",
            "选课申请", "志愿选课", "选课功能", "课程选择", "可选课程", "可选课程列表", "选课列表", "方案内课程", "方案外课程" },
        new [] { "选课批次", "选课轮次", "选课时间", "选课阶段", "当前选课批次", "选课学期",
            "个人课表", "我的课表", "选课结果", "选课结果查询", "课表查询", "退课" },
        new [] { "请登录", "重新登录", "立即登录", "统一身份认证登录", "登录", "登 录" },
        // IDs on the official post-CAS round selection screen, not values.
        new [] { "cvStageModeName" }, new [] { "cvCourseSelectionStrategy" },
        new [] { "stateMsg", "cvStageStartTime", "cvStageEndTime" }
    };

    // Strip any query/fragment immediately. Do not inspect CAS parameters.
    internal static string Site(string value)
    {
        if (String.IsNullOrWhiteSpace(value)) return "unknown";
        if (value.StartsWith("chrome-error:", StringComparison.OrdinalIgnoreCase) ||
            value.StartsWith("edge-error:", StringComparison.OrdinalIgnoreCase)) return "browser_error";
        if (!value.StartsWith("https://", StringComparison.OrdinalIgnoreCase)) return "other";
        int end = value.IndexOfAny(new [] { '/', '?', '#' }, 8);
        string authority = end < 0 ? value.Substring(8) : value.Substring(8, end - 8);
        if (authority.EndsWith(":443", StringComparison.Ordinal))
            authority = authority.Substring(0, authority.Length - 4);
        if (authority.Equals("jwxk.jnu.edu.cn", StringComparison.OrdinalIgnoreCase)) return "course";
        if (authority.Equals("auth4.jnu.edu.cn", StringComparison.OrdinalIgnoreCase) ||
            authority.Equals("icas.jnu.edu.cn", StringComparison.OrdinalIgnoreCase)) return "login";
        return "other";
    }

    internal static string Decide(string site, Func<int, bool> has, bool selectedSchool = false)
    {
        // An error page has no usable origin. The selected tab can only signal failure.
        if (site == "browser_error") return selectedSchool ? "network" : "unknown";
        if (site != "course" && site != "login") return site;
        if (has(0)) return "network";
        if (site == "login") return "login";
        if (has(5)) return "login";
        if (has(6) && has(7) && has(8)) return "signed_in";
        if (has(3) && (has(1) || has(2))) return "signed_in";
        if (has(1) && has(2) && has(4)) return "signed_in";
        return "course";
    }

    static Condition Names(string[] values)
    {
        Condition[] matches = new Condition[values.Length];
        for (int i = 0; i < values.Length; i++)
            matches[i] = new PropertyCondition(AutomationElement.NameProperty, values[i]);
        return new OrCondition(matches);
    }

    static Condition Role(ControlType role)
    {
        return new PropertyCondition(AutomationElement.ControlTypeProperty, role);
    }

    static bool InDocument(AutomationElement item, AutomationElement doc)
    {
        // Reject matches inside frames or any editing control. Never retrieve their values.
        for (int depth = 0; item != null && depth < 48; depth++)
        {
            if (Automation.Compare(item, doc)) return true;
            ControlType kind = item.Current.ControlType;
            if (kind == ControlType.Document || kind == ControlType.Edit ||
                kind == ControlType.ComboBox || item.Current.IsPassword) return false;
            item = TreeWalker.RawViewWalker.GetParent(item);
        }
        return false;
    }

    static string DocumentSite(AutomationElement doc)
    {
        object pattern;
        if (!doc.TryGetCurrentPattern(ValuePattern.Pattern, out pattern)) return "unknown";
        return Site(((ValuePattern)pattern).Current.Value);
    }

    static string Observe()
    {
        IntPtr hwnd = GetForegroundWindow();
        uint pid;
        if (hwnd == IntPtr.Zero || GetWindowThreadProcessId(hwnd, out pid) == 0) return "other";
        using (Process process = Process.GetProcessById((int)pid))
            if (!process.ProcessName.Equals("msedge", StringComparison.OrdinalIgnoreCase)) return "other";
        AutomationElement win = AutomationElement.FromHandle(hwnd);
        if (win.Current.ClassName != "Chrome_WidgetWin_1") return "other";
        Condition visible = new PropertyCondition(AutomationElement.IsOffscreenProperty, false);
        AutomationElement doc = win.FindFirst(TreeScope.Descendants,
            new AndCondition(Role(ControlType.Document), visible));
        if (doc == null) return "unknown";
        // Side panes, popups and embedded documents cannot establish the main site.
        var outer = win.Current.BoundingRectangle;
        var inner = doc.Current.BoundingRectangle;
        if (outer.IsEmpty || inner.IsEmpty || inner.Width < outer.Width * .50 ||
            inner.Height < outer.Height * .35) return "unknown";
        AutomationElement ancestor = TreeWalker.RawViewWalker.GetParent(doc);
        if (!InDocument(ancestor, win) || GetForegroundWindow() != hwnd) return "unknown";
        string site = DocumentSite(doc);
        if (site == "browser_error")
        {
            // Match a selected browser tab by an exact bare hostname only. Do not read its text.
            AutomationElement tab = win.FindFirst(TreeScope.Descendants,
                new AndCondition(Role(ControlType.TabItem), visible, Names(SchoolTabs),
                    new PropertyCondition(SelectionItemPattern.IsSelectedProperty, true)));
            bool matched = tab != null && InDocument(tab, win) && GetForegroundWindow() == hwnd &&
                !doc.Current.IsOffscreen && DocumentSite(doc) == site;
            return Decide(site, null, matched);
        }
        if (site != "course" && site != "login") return site;
        Condition labels = new AndCondition(visible,
            new PropertyCondition(AutomationElement.IsPasswordProperty, false),
            new OrCondition(Role(ControlType.Text), Role(ControlType.Button), Role(ControlType.Hyperlink),
                Role(ControlType.MenuItem), Role(ControlType.ListItem), Role(ControlType.TabItem),
                Role(ControlType.Group), Role(ControlType.Custom)));
        bool?[] cached = new bool?[Markers.Length];
        string state = Decide(site, delegate(int group) {
            if (cached[group].HasValue) return cached[group].Value;
            if (GetForegroundWindow() != hwnd || doc.Current.IsOffscreen || DocumentSite(doc) != site)
                throw new InvalidOperationException();
            if (group >= 6)
            {
                foreach (string id in Markers[group])
                {
                    AutomationElement stage = doc.FindFirst(TreeScope.Descendants, new AndCondition(
                        visible, new PropertyCondition(AutomationElement.AutomationIdProperty, id)));
                    if (stage != null && InDocument(stage, doc)) return true;
                }
                return false;
            }
            Condition names = Names(Markers[group]);
            bool found = group == 0 && doc.FindFirst(TreeScope.Element, names) != null;
            if (!found)
            {
                AutomationElement item = doc.FindFirst(TreeScope.Descendants, new AndCondition(labels, names));
                found = item != null && InDocument(item, doc);
            }
            cached[group] = found;
            return found;
        });
        if (GetForegroundWindow() != hwnd || doc.Current.IsOffscreen || DocumentSite(doc) != site)
            return "unknown";
        return state;
    }

    [MTAThread]
    public static void Main()
    {
        const int interval = 1200, timeout = 4000, limit = 6 * 60 * 1000;
        Stopwatch elapsed = Stopwatch.StartNew();
        ManualResetEvent stop = new ManualResetEvent(false);
        Thread input = new Thread(delegate() {
            try {
                string line;
                while ((line = Console.ReadLine()) != null)
                    if (line.Trim().Equals("stop", StringComparison.OrdinalIgnoreCase)) break;
            } catch { }
            stop.Set();
        });
        input.IsBackground = true;
        input.Start();
        // UI Automation providers may stall. Never queue overlapping scans or reuse a stale result.
        int busy = 0;
        while (elapsed.ElapsedMilliseconds < limit && !stop.WaitOne(0))
        {
            long tick = elapsed.ElapsedMilliseconds;
            string result = "unknown";
            if (Interlocked.CompareExchange(ref busy, 1, 0) == 0)
            {
                // Keep the completion signal local. A late provider never changes a later tick.
                ManualResetEvent ready = new ManualResetEvent(false);
                string observed = "unknown";
                ThreadPool.QueueUserWorkItem(delegate {
                    try { if (!stop.WaitOne(0)) observed = Observe(); } catch { }
                    ready.Set();
                    Interlocked.Exchange(ref busy, 0);
                });
                int wait = (int)Math.Min(timeout, limit - tick);
                int signal = WaitHandle.WaitAny(new WaitHandle[] { stop, ready }, wait);
                if (signal == 0) break;
                if (signal == 1)
                {
                    result = observed;
                    ready.Dispose();
                }
            }
            int delay = (int)Math.Max(0L, Math.Min(tick + interval, limit) - elapsed.ElapsedMilliseconds);
            if (stop.WaitOne(delay) || elapsed.ElapsedMilliseconds >= limit) break;
            try {
                Console.WriteLine(result);
                Console.Out.Flush();
            } catch { break; }
        }
    }
}
