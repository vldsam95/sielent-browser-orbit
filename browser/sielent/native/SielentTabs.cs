// Operates exclusively on Chromium's native frame accessibility provider.
// The caller supplies a verified profile-owned browser PID and HWND.
using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;
using System.Windows.Automation;

internal sealed class BrowserFrame
{
    [DllImport("user32.dll")]
    private static extern uint GetWindowThreadProcessId(IntPtr hwnd, out uint process);
    [DllImport("user32.dll", CharSet=CharSet.Unicode)]
    private static extern int GetClassName(IntPtr hwnd, StringBuilder text, int size);

    private readonly long handle;
    private readonly int pid;
    private readonly AutomationElement root;
    private readonly TreeWalker walker = TreeWalker.RawViewWalker;
    private const int TraversalLimit = 3500;

    internal BrowserFrame(long handle, int pid)
    {
        this.handle = handle;
        this.pid = pid;
        var hwnd = new IntPtr(handle);
        uint owner;
        GetWindowThreadProcessId(hwnd, out owner);
        var cls = new StringBuilder(128);
        GetClassName(hwnd, cls, cls.Capacity);
        if (pid <= 0 || owner != pid || !cls.ToString().StartsWith("Chrome_WidgetWin_", StringComparison.Ordinal))
            throw new InvalidOperationException("This window is no longer an owned Chromium frame.");
        root = AutomationElement.FromHandle(hwnd);
        if (root == null || root.Current.ProcessId != pid)
            throw new InvalidOperationException("Chromium accessibility is not available for this frame.");
    }

    // Do not evaluate page names, URLs or fields. Stop at every renderer/window boundary.
    private IEnumerable<AutomationElement> ChromeChildren(AutomationElement parent)
    {
        var child = walker.GetFirstChild(parent);
        while (child != null)
        {
            var current = child.Current;
            if (current.ProcessId == pid && current.ControlType != ControlType.Document
                && current.ClassName != "Chrome_RenderWidgetHostHWND" && current.ClassName != "WebView")
                yield return child;
            child = walker.GetNextSibling(child);
        }
    }

    private IEnumerable<AutomationElement> Descendants(AutomationElement start, int maxDepth)
    {
        var nodes = new Queue<KeyValuePair<AutomationElement,int>>();
        nodes.Enqueue(new KeyValuePair<AutomationElement,int>(start,0));
        int scanned = 0;
        while (nodes.Count > 0)
        {
            var entry = nodes.Dequeue();
            if (entry.Value >= maxDepth) continue;
            foreach (var child in ChromeChildren(entry.Key))
            {
                if (++scanned > TraversalLimit)
                    throw new InvalidOperationException("Chromium frame control tree is too large to inspect.");
                yield return child;
                nodes.Enqueue(new KeyValuePair<AutomationElement,int>(child,entry.Value+1));
            }
        }
    }

    private List<AutomationElement> Items()
    {
        foreach (var node in Descendants(root,20))
        {
            var current = node.Current;
            if (current.ClassName == "TabStrip" || current.ClassName == "TabContainer"
                || current.ClassName.Contains("TabStripRegion"))
            {
                var tabs = Descendants(node,12).Where(item => item.Current.ControlType == ControlType.TabItem).ToList();
                if (tabs.Count > 0) return tabs;
            }
        }
        throw new InvalidOperationException("No native tab strip is exposed in this Chromium window.");
    }

    private string Id(AutomationElement item)
    {
        var id = item.GetRuntimeId();
        if (id == null || id.Length == 0)
            throw new InvalidOperationException("This Chromium tab has no native identifier.");
        return "native:" + handle.ToString(CultureInfo.InvariantCulture) + ":"
            + String.Join(".",id.Select(n => n.ToString(CultureInfo.InvariantCulture)).ToArray());
    }

    private object Row(AutomationElement item)
    {
        object pattern;
        bool selected = item.TryGetCurrentPattern(SelectionItemPattern.Pattern, out pattern)
            && ((SelectionItemPattern)pattern).Current.IsSelected;
        return new { id=Id(item), title=item.Current.Name, url="", selected=selected, window_id=handle, native=true };
    }

    private AutomationElement Require(string id)
    {
        foreach (var item in Items()) if (String.Equals(Id(item),id,StringComparison.Ordinal)) return item;
        throw new InvalidOperationException("This tab no longer exists in the selected window.");
    }

    private static void Select(AutomationElement item)
    {
        object pattern;
        if (!item.TryGetCurrentPattern(SelectionItemPattern.Pattern, out pattern))
            throw new InvalidOperationException("This tab has no native selection action.");
        ((SelectionItemPattern)pattern).Select();
    }

    private static void Invoke(AutomationElement button)
    {
        object pattern;
        if (button == null || !button.TryGetCurrentPattern(InvokePattern.Pattern,out pattern))
            throw new InvalidOperationException("Chromium did not expose this native tab button.");
        ((InvokePattern)pattern).Invoke();
    }

    private static bool NamedButton(AutomationElement element, string action)
    {
        var p = element.Current;
        if (p.ControlType != ControlType.Button) return false;
        return p.ClassName.IndexOf(action,StringComparison.OrdinalIgnoreCase) >= 0
            || p.AutomationId.IndexOf(action,StringComparison.OrdinalIgnoreCase) >= 0;
    }

    // Chromium can retire an accessibility node while animating tab changes.
    // Retrying a read is safe. Never repeat an invocation as part of recovery.
    private static T Read<T>(Func<T> query)
    {
        for (int attempt=0; ; attempt++)
        {
            try { return query(); }
            catch (ElementNotAvailableException) { if (attempt == 2) throw; }
            catch (COMException) { if (attempt == 2) throw; }
            Thread.Sleep(65);
        }
    }

    private bool StillExists(string id)
    {
        uint owner;
        GetWindowThreadProcessId(new IntPtr(handle), out owner);
        return owner == pid && Read(() => Items().Any(i => Id(i) == id));
    }

    internal object Run(string action,string id)
    {
        if (action == "list") return Read(() => Items().Select(Row).ToList());
        if (action == "select")
        {
            var item = Require(id);
            Select(item);
            return Row(item);
        }
        if (action == "new")
        {
            var before = new HashSet<string>(Items().Select(Id));
            var button = Descendants(root,20).FirstOrDefault(n => NamedButton(n,"NewTab"));
            Invoke(button);
            for (int n=0; n<16; n++)
            {
                var added = Items().Where(i => !before.Contains(Id(i))).ToList();
                if (added.Count == 1) return Row(added[0]);
                if (added.Count > 1) throw new InvalidOperationException("Several tabs opened concurrently.");
                Thread.Sleep(50);
            }
            throw new InvalidOperationException("The new tab could not be identified.");
        }
        if (action == "close")
        {
            var target = Require(id);
            var button = Descendants(target,5).FirstOrDefault(n => NamedButton(n,"Close"));
            if (button == null || !button.Current.IsEnabled)
            {
                Select(target);
                button = Descendants(target,5).FirstOrDefault(n => NamedButton(n,"Close"));
            }
            Invoke(button);
            for (int n=0; n<8; n++)
            {
                Thread.Sleep(50);
                if (!StillExists(id)) return new { closed=true, id=id };
            }
            throw new InvalidOperationException("Tab close was requested. Check the browser for a confirmation.");
        }
        throw new InvalidOperationException("Unknown native tab operation.");
    }
}

internal static class Program
{
    [MTAThread]
    private static int Main(string[] args)
    {
        Console.OutputEncoding = new UTF8Encoding(false);
        try
        {
            if (args.Length < 3 || args.Length > 4) throw new ArgumentException("Expected action, window and owner PID.");
            var frame = new BrowserFrame(Int64.Parse(args[1],CultureInfo.InvariantCulture),
                                        Int32.Parse(args[2],CultureInfo.InvariantCulture));
            object result = frame.Run(args[0],args.Length == 4 ? args[3] : "");
            Console.WriteLine(new JavaScriptSerializer().Serialize(result));
            return 0;
        }
        catch (Exception e)
        {
            Console.Error.WriteLine(String.IsNullOrWhiteSpace(e.Message) ? e.GetType().Name : e.Message);
            return 1;
        }
    }
}
