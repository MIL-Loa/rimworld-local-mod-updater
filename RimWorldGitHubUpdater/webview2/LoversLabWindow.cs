using System;
using System.Collections.Generic;
using System.Drawing;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Windows.Forms;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

internal static class LoversLab
{
    private static readonly bool English = Environment.GetEnvironmentVariable("RIMWORLD_UPDATER_LANGUAGE") == "en";
    internal static string Local(string korean, string english) => English ? english : korean;

    internal const string LoginUrl = "https://www.loverslab.com/login/";
    internal const string SettingsUrl = "https://www.loverslab.com/settings/";
    internal const int MaxDownloadActions = 3;
    private static readonly Regex FilePage = new Regex(@"^/files/file/([0-9]+)(?:-[^/]+)?(?:/|$)", RegexOptions.IgnoreCase);
    private static readonly HashSet<string> Extensions = new HashSet<string>(StringComparer.OrdinalIgnoreCase)
        { ".zip", ".rar", ".7z", ".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp" };

    internal static bool IsSite(string address)
    {
        Uri uri;
        return Uri.TryCreate(address, UriKind.Absolute, out uri)
            && uri.Scheme == Uri.UriSchemeHttps && uri.IsDefaultPort && uri.UserInfo.Length == 0
            && (uri.Host == "www.loverslab.com" || uri.Host == "loverslab.com");
    }

    internal static bool IsCommunitySite(string address)
    {
        Uri uri;
        return Uri.TryCreate(address, UriKind.Absolute, out uri)
            && uri.Scheme == Uri.UriSchemeHttps && uri.IsDefaultPort && uri.UserInfo.Length == 0
            && (uri.Host == "arca.live" || uri.Host == "www.arca.live"
                || uri.Host == "gall.dcinside.com" || uri.Host == "m.dcinside.com");
    }

    internal static string FileId(string address)
    {
        if (!IsSite(address)) return "";
        return FilePage.Match(new Uri(address).AbsolutePath).Groups[1].Value;
    }

    internal static bool IsArchive(string name)
    {
        return Extensions.Contains(Path.GetExtension(name));
    }

    internal static bool IsModDownload(string expectedId, string downloadUrl, string pageUrl)
    {
        string downloadId = FileId(downloadUrl);
        return expectedId.Length > 0 && IsSite(downloadUrl)
            && (downloadId.Length > 0 ? downloadId : FileId(pageUrl)) == expectedId;
    }

    internal static string SelectDownloadLink(string fileId, string page, string preferred, string[][] links,
                                              ISet<string> attempted)
    {
        if (fileId.Length == 0 || FileId(page) != fileId || links == null || links.Length > 100 ||
            attempted.Count >= MaxDownloadActions)
            return null;
        var options = new Dictionary<string, bool>(StringComparer.Ordinal);
        foreach (var link in links)
        {
            if (link == null || link.Length == 0 || FileId(link[0]) != fileId)
                continue;
            var url = new Uri(link[0]);
            var actions = url.Query.TrimStart('?').Split('&')
                .Where(parameter => parameter.StartsWith("do=", StringComparison.Ordinal));
            if (!actions.SequenceEqual(new[] { "do=download" }))
                continue;
            bool matches = !string.IsNullOrWhiteSpace(preferred) &&
                link.Skip(1).Any(name => string.Equals(name?.Trim(), preferred.Trim(), StringComparison.OrdinalIgnoreCase));
            options.TryGetValue(link[0], out bool previous);
            options[link[0]] = previous || matches;
        }
        var matchesForFile = options.Where(option => options.Count == 1 || option.Value).Select(option => option.Key).ToArray();
        return matchesForFile.Length == 1 && !attempted.Contains(matchesForFile[0]) ? matchesForFile[0] : null;
    }

    internal static readonly Lazy<string> DownloadAction = new Lazy<string>(() =>
    {
        using (var source = new StreamReader(typeof(LoversLab).Assembly.GetManifestResourceStream("LoversLabDownload.js")))
            return source.ReadToEnd().Trim();
    });

    internal static string DownloadDiagnostic(CoreWebView2DownloadInterruptReason reason, long received, ulong? total)
    {
        string description = reason switch
        {
            CoreWebView2DownloadInterruptReason.FileFailed => LoversLab.Local("다운로드 파일을 저장하는 중 오류가 발생했습니다.", "An error occurred while saving the download."),
            CoreWebView2DownloadInterruptReason.FileAccessDenied => LoversLab.Local("파일 저장 권한이 거부됐습니다.", "Permission to save the file was denied."),
            CoreWebView2DownloadInterruptReason.FileNoSpace => LoversLab.Local("파일을 저장할 디스크 공간이 부족합니다.", "There is not enough disk space to save the file."),
            CoreWebView2DownloadInterruptReason.FileBlockedByPolicy => LoversLab.Local("Windows 또는 브라우저 정책에서 파일을 차단했습니다.", "Windows or a browser policy blocked the file."),
            CoreWebView2DownloadInterruptReason.FileNameTooLong => LoversLab.Local("저장 경로나 파일 이름이 너무 깁니다.", "The save path or file name is too long."),
            CoreWebView2DownloadInterruptReason.FileSecurityCheckFailed => LoversLab.Local("파일 보안 검사를 완료하지 못했습니다.", "The file security check could not finish."),
            CoreWebView2DownloadInterruptReason.FileMalicious => LoversLab.Local("브라우저에서 파일을 위험으로 분류했습니다.", "The browser marked the file as unsafe."),
            CoreWebView2DownloadInterruptReason.NetworkDisconnected => LoversLab.Local("다운로드 중 네트워크 연결이 끊겼습니다.", "The network disconnected during the download."),
            CoreWebView2DownloadInterruptReason.NetworkTimeout => LoversLab.Local("다운로드 응답 시간이 초과됐습니다.", "The download timed out."),
            CoreWebView2DownloadInterruptReason.NetworkFailed => LoversLab.Local("다운로드 중 네트워크 오류가 발생했습니다.", "A network error interrupted the download."),
            CoreWebView2DownloadInterruptReason.ServerUnauthorized => LoversLab.Local("서버에서 로그인을 요구했습니다.", "The server required sign-in."),
            CoreWebView2DownloadInterruptReason.ServerForbidden => LoversLab.Local("서버에서 다운로드 권한을 거부했습니다.", "The server denied permission to download."),
            CoreWebView2DownloadInterruptReason.ServerContentLengthMismatch => LoversLab.Local("서버에서 보낸 파일 크기가 예상과 다릅니다.", "The server sent an unexpected file size."),
            CoreWebView2DownloadInterruptReason.UserCanceled => LoversLab.Local("WebView2에서 다운로드가 취소됐습니다.", "The download was canceled in WebView2."),
            _ => LoversLab.Local("다운로드가 중단됐습니다.", "The download was interrupted."),
        };
        string size = FormatDownloadSize(received);
        if (total > 0) size += " / " + FormatDownloadSize(total.Value);
        return LoversLab.Local($"{description}\nWebView2 코드 {reason} ({(int)reason}) · 받은 파일 크기 {size}", $"{description}\nWebView2 code {reason} ({(int)reason}) · Downloaded {size}");
    }

    internal static string FormatDownloadSize(decimal bytes)
    {
        if (bytes < 1024) return $"{bytes} B";
        if (bytes < 1024m * 1024m) return $"{bytes / 1024m:0.00} KiB";
        return $"{bytes / (1024m * 1024m):0.00} MiB";
    }

    [STAThread]
    private static int Main(string[] args)
    {
        if (args.Length < 4 || args.Length > 5) return 2;
        string mode = args.Length == 5 ? args[4] : "";
        if (mode != "" && mode != "account" && mode != "metadata" && mode != "community") return 2;
        if (mode == "community" ? !IsCommunitySite(args[1]) : args[1].Length > 0 && FileId(args[1]).Length == 0)
            return 2;

        try
        {
            string architecture = RuntimeInformation.ProcessArchitecture.ToString().ToLowerInvariant();
            CoreWebView2Environment.SetLoaderDllFolderPath(Path.Combine(AppDomain.CurrentDomain.BaseDirectory, architecture));
            CoreWebView2Environment.GetAvailableBrowserVersionString();
            Application.EnableVisualStyles();
            Application.SetCompatibleTextRenderingDefault(false);
            using (var window = new LoversLabWindow(args[0], args[1], args[2], args[3], mode))
            {
                Application.Run(window);
                if (window.ResultName != null)
                    Console.WriteLine(Convert.ToBase64String(Encoding.UTF8.GetBytes(window.ResultName)));
                return window.ExitCode;
            }
        }
        catch (WebView2RuntimeNotFoundException) { return 3; }
        catch (Exception error)
        {
            Console.WriteLine(error.HResult.ToString("X8", CultureInfo.InvariantCulture));
            return 2;
        }
    }
}

internal sealed class LoversLabWindow : Form
{
    private const long MaxBytes = 1024L * 1024 * 1024;
    private readonly string modUrl;
    private readonly string fileId;
    private readonly string preferred;
    private readonly string targetPath;
    private readonly string mode;
    private bool IsCommunity => mode == "community";
    private readonly WebView2 view = new WebView2();
    private readonly Label status = new Label();
    private readonly Label downloadStatus = new Label();
    private readonly Panel downloadGauge = new Panel();
    private readonly FlowLayoutPanel toolbar = new FlowLayoutPanel();
    private readonly JavaScriptSerializer json = new JavaScriptSerializer { MaxJsonLength = 4000000 };
    private readonly HashSet<string> clicked = new HashSet<string>();
    private readonly Timer downloadDiscovery = new Timer { Interval = 650 };
    private readonly Button copyError;
    private long navigationGeneration;
    private DateTime discoverUntil;
    private bool findingDownload;
    private CoreWebView2DownloadOperation active;
    private double downloadFraction;
    private long elapsedReport;
    private readonly System.Diagnostics.Stopwatch transferClock = new System.Diagnostics.Stopwatch();
    private bool IsDownloading => active != null && active.State == CoreWebView2DownloadState.InProgress;
    private bool ready;

    internal int ExitCode { get; private set; } = 1;
    internal string ResultName { get; private set; }

    internal LoversLabWindow(string profile, string modUrl, string preferred, string targetPath, string mode)
    {
        this.modUrl = modUrl;
        fileId = LoversLab.FileId(modUrl);
        this.preferred = preferred;
        this.targetPath = targetPath;
        this.mode = mode;

        Text = IsCommunity ? LoversLab.Local("림월드 로컬 모드 업데이터 · 게시글 파일 찾기", "RimWorld Local Mod Updater · Find Files in Post") : LoversLab.Local("림월드 로컬 모드 업데이터 · LoversLab", "RimWorld Local Mod Updater · LoversLab");
        ClientSize = new Size(920, 670);
        MinimumSize = new Size(620, 420);
        StartPosition = FormStartPosition.CenterScreen;
        view.Dock = DockStyle.Fill;
        toolbar.Dock = DockStyle.Top;
        toolbar.AutoSize = true;
        toolbar.Padding = new Padding(6);
        toolbar.Enabled = false;
        if (IsCommunity)
            AddButton(LoversLab.Local("이 게시글에서 파일 찾기", "Find Files in This Post"), async () => await CaptureCommunityPage());
        else
            AddButton(LoversLab.Local("로그인 페이지", "Sign-in Page"), () => view.CoreWebView2.Navigate(LoversLab.LoginUrl));
        if (modUrl.Length > 0)
            AddButton(LoversLab.Local("등록한 모드 페이지", "Registered Mod Page"), () => view.CoreWebView2.Navigate(modUrl));
        AddButton(LoversLab.Local("다시 열기", "Reload"), () =>
        {
            clicked.Clear();
            view.CoreWebView2.Reload();
        });
        if (modUrl.Length > 0 && !IsCommunity)
        {
            copyError = AddButton(LoversLab.Local("오류 복사", "Copy Error"), CopyDownloadError);
            copyError.Enabled = false;
        }
        AddButton(LoversLab.Local("닫기", "Close"), Close);
        status.Text = LoversLab.Local("브라우저 창을 준비하는 중…", "Preparing the browser window…");
        status.Dock = DockStyle.Bottom;
        status.Height = 33;
        status.Padding = new Padding(8, 3, 8, 3);
        status.TextAlign = ContentAlignment.MiddleLeft;
        downloadStatus.Dock = DockStyle.Bottom;
        downloadStatus.Height = 46;
        downloadStatus.Padding = status.Padding;
        downloadStatus.TextAlign = ContentAlignment.MiddleLeft;
        downloadStatus.Visible = false;
        downloadGauge.Dock = DockStyle.Bottom;
        downloadGauge.Height = 10;
        downloadGauge.BackColor = Color.FromArgb(219, 229, 224);
        downloadGauge.Visible = false;
        downloadGauge.Paint += (sender, args) =>
        {
            using (var green = new SolidBrush(Color.FromArgb(35, 133, 75)))
                args.Graphics.FillRectangle(green, 0, 0,
                    (float)(downloadGauge.ClientSize.Width * downloadFraction), downloadGauge.ClientSize.Height);
        };
        Controls.Add(view);
        Controls.Add(downloadStatus);
        Controls.Add(status);
        Controls.Add(downloadGauge);
        Controls.Add(toolbar);
        var timer = new Timer { Interval = 15000 };
        if (mode.Length > 0 && !IsCommunity)
        {
            Opacity = 0;
            ShowInTaskbar = false;
            timer.Tick += (sender, args) => Close();
            timer.Start();
        }
        downloadDiscovery.Tick += async (sender, args) => await FindDownload();
        FormClosed += (sender, args) =>
        {
            timer.Dispose();
            downloadDiscovery.Dispose();
        };

        Shown += async (sender, args) =>
        {
            try
            {
                var environment = await CoreWebView2Environment.CreateAsync(userDataFolder: profile);
                if (IsDisposed) return;
                await view.EnsureCoreWebView2Async(environment);
                if (IsDisposed) return;
                view.AllowExternalDrop = false;
                var core = view.CoreWebView2;
                core.Settings.IsWebMessageEnabled = false;
                core.Settings.AreHostObjectsAllowed = false;
                core.Settings.IsPasswordAutosaveEnabled = false;
                core.Settings.IsGeneralAutofillEnabled = false;
                core.NavigationStarting += (s, e) =>
                {
                    if (!CanNavigate(e.Uri))
                    {
                        e.Cancel = true;
                        status.Text = LoversLab.Local("지원하는 사이트 안에서만 탐색할 수 있습니다.", "Navigation is limited to the supported site.");
                    }
                    else
                    {
                        ++navigationGeneration;
                        downloadDiscovery.Stop();
                    }
                };
                core.NewWindowRequested += (s, e) =>
                {
                    e.Handled = true;
                    if (e.IsUserInitiated && CanNavigate(e.Uri)) core.Navigate(e.Uri);
                };
                core.NavigationCompleted += NavigationCompleted;
                core.DownloadStarting += DownloadStarting;
                core.ProcessFailed += (s, e) => status.Text = LoversLab.Local("페이지 실행이 중단됐습니다. [다시 열기]를 누르세요.", "The page stopped responding. Click [Reload].");
                ready = true;
                toolbar.Enabled = true;
                core.Navigate(mode == "account" ? LoversLab.SettingsUrl
                    : modUrl.Length == 0 ? LoversLab.LoginUrl : modUrl);
            }
            catch (WebView2RuntimeNotFoundException)
            {
                ExitCode = 3;
                if (!IsDisposed) Close();
            }
            catch (Exception error)
            {
                Console.WriteLine(error.HResult.ToString("X8", CultureInfo.InvariantCulture));
                ExitCode = 2;
                if (!IsDisposed) Close();
            }
        };
        FormClosing += (sender, args) =>
        {
            if (IsDownloading || (active != null && active.CanResume))
                active.Cancel();
            if (mode.Length == 0 && modUrl.Length == 0 && ready && ExitCode == 1) ExitCode = 0;
        };
    }

    private bool CanNavigate(string url)
    {
        return IsCommunity ? LoversLab.IsCommunitySite(url) : LoversLab.IsSite(url);
    }

    private async System.Threading.Tasks.Task CaptureCommunityPage()
    {
        var core = view.CoreWebView2;
        if (!LoversLab.IsCommunitySite(core.Source)) return;
        try
        {
            string raw = await core.ExecuteScriptAsync(@"(() => {
                const blocks = document.querySelectorAll('.write_div, .appending_file, .article-content, .thum-txtin');
                const html = Array.from(blocks, block => block.outerHTML).join('');
                return JSON.stringify({ url: location.href, html: html.slice(0, 2000000) });
            })()");
            if (IsDisposed) return;
            string payload = json.Deserialize<string>(raw);
            var page = json.Deserialize<Dictionary<string, string>>(payload);
            if (page == null || !page.TryGetValue("html", out string html) || string.IsNullOrEmpty(html))
            {
                status.Text = LoversLab.Local("본문이 아직 열리지 않았습니다. 게시글이 표시되면 다시 눌러 주세요.", "The post body has not loaded. Try again once the post is visible.");
                return;
            }
            ResultName = payload;
            ExitCode = 0;
            Close();
        }
        catch (Exception error) when (error is COMException || error is InvalidOperationException || error is ArgumentException)
        {
            if (!IsDisposed) status.Text = LoversLab.Local("게시글을 읽지 못했습니다. [다시 열기]를 눌러 주세요.", "Could not read the post. Click [Reload].");
        }
    }

    private Button AddButton(string label, Action action)
    {
        var button = new Button { Text = label, AutoSize = true };
        button.Click += (sender, args) => action();
        toolbar.Controls.Add(button);
        return button;
    }

    private void CopyDownloadError()
    {
        try
        {
            Clipboard.SetText(downloadStatus.Text);
            status.Text = LoversLab.Local("다운로드 오류를 복사했습니다.", "Copied the download error.");
        }
        catch (ExternalException)
        {
            status.Text = LoversLab.Local("오류를 복사하지 못했습니다. 잠시 뒤 다시 눌러 주세요.", "Could not copy the error. Try again.");
        }
    }

    private void ReportDownloadError(string message)
    {
        downloadStatus.Text = message;
        downloadStatus.Visible = true;
        copyError.Enabled = true;
    }

    private void ReportDownloadProgress(long received, ulong? total)
    {
        bool known = total.GetValueOrDefault() > 0;
        downloadFraction = known ? Math.Min(1.0, received / (double)total.Value) : 0;
        downloadGauge.Visible = known;
        downloadGauge.Invalidate();
        double displayFraction = Math.Floor(downloadFraction * 1000) / 1000;
        status.Text = known
            ? LoversLab.Local($"모드 파일을 내려받는 중… {displayFraction:P1} · {LoversLab.FormatDownloadSize(received)} / {LoversLab.FormatDownloadSize(total.Value)}",
                $"Downloading mod file… {displayFraction:P1} · {LoversLab.FormatDownloadSize(received)} / {LoversLab.FormatDownloadSize(total.Value)}")
            : LoversLab.Local($"모드 파일을 내려받는 중… {LoversLab.FormatDownloadSize(received)} / 전체 크기 확인 불가",
                $"Downloading mod file… {LoversLab.FormatDownloadSize(received)} / total size unknown");
        Console.WriteLine(FormattableString.Invariant($"DOWNLOAD {received} {total.GetValueOrDefault()}"));
        Console.Out.Flush();
    }

    private async void NavigationCompleted(object sender, CoreWebView2NavigationCompletedEventArgs args)
    {
        if (IsDownloading || IsDisposed) return;
        if (IsCommunity)
        {
            status.Text = args.IsSuccess
                ? LoversLab.Local("게시글 본문이 보이면 [이 게시글에서 파일 찾기]를 누르세요.", "Once the post is visible, click [Find Files in This Post].")
                : LoversLab.Local($"게시글을 열지 못했습니다 ({args.WebErrorStatus}). [다시 열기]를 눌러 주세요.", $"Could not open the post ({args.WebErrorStatus}). Click [Reload].");
            return;
        }
        if (mode.Length > 0)
        {
            await ReadPage(args);
            return;
        }
        if (!args.IsSuccess)
        {
            if (args.WebErrorStatus != CoreWebView2WebErrorStatus.OperationCanceled)
            {
                string detail = args.HttpStatusCode >= 400 ? "HTTP " + args.HttpStatusCode : args.WebErrorStatus.ToString();
                status.Text = LoversLab.Local($"페이지 열기 실패 ({detail}). [로그인 페이지] 또는 [다시 열기]를 사용할 수 있습니다.",
                    $"Could not open the page ({detail}). Use [Sign-in Page] or [Reload].");
            }
            return;
        }
        if (modUrl.Length == 0)
        {
            status.Text = LoversLab.Local("사이트에서 로그인한 뒤 이 창을 닫으세요.", "Sign in on the site, then close this window.");
            return;
        }
        status.Text = LoversLab.Local("로그인이 필요하면 로그인한 뒤 [등록한 모드 페이지]로 돌아오세요. 파일 선택은 이 창에서 할 수 있습니다.", "If sign-in is required, sign in and return to [Registered Mod Page]. Choose the download in this window.");
        if (LoversLab.FileId(view.CoreWebView2.Source) == fileId && clicked.Count < LoversLab.MaxDownloadActions)
        {
            // A file chooser can load after the mod page has finished navigating.
            discoverUntil = DateTime.UtcNow.AddSeconds(15);
            downloadDiscovery.Start();
            await FindDownload();
        }
    }

    private async System.Threading.Tasks.Task FindDownload()
    {
        if (IsDisposed || findingDownload) return;
        if (IsDownloading || DateTime.UtcNow >= discoverUntil || clicked.Count >= LoversLab.MaxDownloadActions)
        {
            downloadDiscovery.Stop();
            return;
        }
        var core = view.CoreWebView2;
        string page = core.Source;
        if (LoversLab.FileId(page) != fileId) return;
        long generation = navigationGeneration;
        findingDownload = true;
        try
        {
            string raw = await core.ExecuteScriptAsync(LoversLab.DownloadAction.Value + "(null)");
            if (IsDisposed || IsDownloading || generation != navigationGeneration || core.Source != page) return;
            var links = json.Deserialize<string[][]>(raw);
            string href = LoversLab.SelectDownloadLink(fileId, page, preferred, links, clicked);
            if (href != null)
            {
                string request = json.Serialize(new { href, links });
                string handled = await core.ExecuteScriptAsync(LoversLab.DownloadAction.Value + "(" + request + ")");
                if (handled == "true") clicked.Add(href);
            }
        }
        catch (Exception error) when (error is COMException || error is InvalidOperationException
                                      || error is ArgumentException || error is NullReferenceException)
        {
            // Keep the page open for the user's manual file selection.
        }
        finally
        {
            findingDownload = false;
        }
    }

    private async System.Threading.Tasks.Task ReadPage(CoreWebView2NavigationCompletedEventArgs args)
    {
        var core = view.CoreWebView2;
        try
        {
            if (!args.IsSuccess || !LoversLab.IsSite(core.Source)) return;
            if (mode == "metadata" && LoversLab.FileId(core.Source) == fileId)
            {
                string raw = await core.ExecuteScriptAsync("document.documentElement.outerHTML.slice(0, 2000000)");
                ResultName = json.Deserialize<string>(raw);
            }
            else if (mode == "account")
            {
                if (new Uri(core.Source).AbsolutePath.TrimEnd('/') == "/login")
                    ResultName = "";
                else
                {
                    string script = @"(() => {
                        let link = document.querySelector('#elUserLink');
                        return link && link.textContent.trim().slice(0, 90);
                    })()";
                    string raw = await core.ExecuteScriptAsync(script);
                    ResultName = json.Deserialize<string>(raw);
                }
            }
            if (IsDisposed) return;
            if (ResultName != null) ExitCode = 0;
            Close();
        }
        catch (Exception error) when (error is COMException || error is InvalidOperationException || error is ArgumentException)
        {
            if (!IsDisposed) Close();
        }
    }

    private void DownloadStarting(object sender, CoreWebView2DownloadStartingEventArgs args)
    {
        var operation = args.DownloadOperation;
        string suggested = Path.GetFileName(args.ResultFilePath);
        args.Handled = true;
        if (mode.Length > 0 || IsDownloading || !LoversLab.IsModDownload(fileId, operation.Uri, view.CoreWebView2.Source))
        {
            args.Cancel = true;
            if (!IsDownloading && fileId.Length > 0)
                ReportDownloadError(LoversLab.Local("다운로드가 등록한 LoversLab 모드와 연결된 파일인지 확인할 수 없습니다.", "Could not verify that the download belongs to the registered LoversLab mod."));
            return;
        }
        if (!LoversLab.IsArchive(suggested))
        {
            args.Cancel = true;
            ReportDownloadError(LoversLab.Local("파일 형식을 지원하지 않습니다. ZIP, 7z, RAR 또는 압축 데이터가 담긴 이미지를 선택하세요.", "Unsupported format. Choose a ZIP, 7z, RAR, or an image containing an archive."));
            return;
        }
        if (operation.TotalBytesToReceive > MaxBytes)
        {
            args.Cancel = true;
            ReportDownloadError(LoversLab.Local("파일이 1GiB 다운로드 한도를 초과했습니다.", "The file exceeds the 1 GiB download limit."));
            return;
        }

        try
        {
            // Inherit the initialized WebView2 profile's Windows permissions.
            Directory.CreateDirectory(Path.GetDirectoryName(targetPath));
        }
        catch (Exception error) when (error is IOException || error is UnauthorizedAccessException)
        {
            args.Cancel = true;
            ReportDownloadError(LoversLab.Local($"임시 다운로드 폴더를 만들 수 없습니다.\nWindows 오류 0x{error.HResult:X8}", $"Could not create the temporary download folder.\nWindows error 0x{error.HResult:X8}"));
            return;
        }

        var previous = active;
        downloadDiscovery.Stop();
        active = operation;
        if (previous != null && previous.CanResume) previous.Cancel();
        args.ResultFilePath = targetPath;
        var sizeLimitReached = false;
        downloadStatus.Visible = false;
        copyError.Enabled = false;
        transferClock.Restart();
        elapsedReport = 0;
        ReportDownloadProgress(0, operation.TotalBytesToReceive);
        active.BytesReceivedChanged += (s, e) =>
        {
            if (active != operation || operation.State != CoreWebView2DownloadState.InProgress) return;
            if (operation.BytesReceived > MaxBytes)
            {
                sizeLimitReached = true;
                operation.Cancel();
            }
            else if (transferClock.ElapsedMilliseconds - elapsedReport >= 150)
            {
                elapsedReport = transferClock.ElapsedMilliseconds;
                ReportDownloadProgress(operation.BytesReceived, operation.TotalBytesToReceive);
            }
        };
        active.StateChanged += (s, e) =>
        {
            if (active != operation || IsDisposed) return;
            if (operation.State == CoreWebView2DownloadState.Completed)
            {
                ReportDownloadProgress(operation.BytesReceived, (ulong)operation.BytesReceived);
                ResultName = suggested;
                ExitCode = 0;
                active = null;
                BeginInvoke((Action)Close);
            }
            else if (operation.State == CoreWebView2DownloadState.Interrupted)
            {
                downloadGauge.Visible = false;
                ReportDownloadError(sizeLimitReached ? LoversLab.Local("파일이 1GiB 다운로드 한도를 초과했습니다.", "The file exceeds the 1 GiB download limit.")
                    : LoversLab.DownloadDiagnostic(operation.InterruptReason, operation.BytesReceived, operation.TotalBytesToReceive));
                status.Text = LoversLab.Local("페이지에서 다시 다운로드할 수 있습니다.", "You can try downloading again from this page.");
                Console.WriteLine("DOWNLOAD RESET");
                Console.Out.Flush();
            }
            else if (operation.State == CoreWebView2DownloadState.InProgress)
            {
                downloadStatus.Visible = false;
                copyError.Enabled = false;
                ReportDownloadProgress(operation.BytesReceived, operation.TotalBytesToReceive);
            }
        };
    }
}
