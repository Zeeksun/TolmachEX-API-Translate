using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static class Launcher
{
    private static readonly string[] Languages = { "en", "ru", "es", "fr", "zh-CN", "ar" };
    private static readonly JavaScriptSerializer Json = new JavaScriptSerializer();
    private static readonly string Root = AppDomain.CurrentDomain.BaseDirectory;

    private static Dictionary<string, object> ReadJson(string root, string relativePath)
    {
        try
        {
            return Json.Deserialize<Dictionary<string, object>>(File.ReadAllText(Path.Combine(root, relativePath)))
                ?? new Dictionary<string, object>();
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        catch (ArgumentException) { }
        catch (InvalidOperationException) { }
        return new Dictionary<string, object>();
    }

    internal static string ReadLanguage(string root)
    {
        object value;
        if (ReadJson(root, @"config\preferences.json").TryGetValue("interfaceLanguage", out value)
            && Array.IndexOf(Languages, value as string) >= 0)
            return (string)value;
        return "en";
    }

    private static Dictionary<string, object> Catalog(string root, string language)
    {
        string relative = @"runtime\app\src\static\locales\" + language + ".json";
        var catalog = ReadJson(root, relative);
        if (catalog.Count == 0)
            catalog = ReadJson(root, Path.Combine(@"temp\update\backup", relative));
        if (catalog.Count == 0)
            catalog = ReadJson(root, Path.Combine(@"temp\update\stage", relative));
        return catalog;
    }

    internal static string Text(string root, string key, string fallback)
    {
        object value;
        string language = ReadLanguage(root);
        if (Catalog(root, language).TryGetValue(key, out value) && value is string)
            return (string)value;
        if (language != "en" && Catalog(root, "en").TryGetValue(key, out value) && value is string)
            return (string)value;
        return fallback;
    }

    [STAThread]
    private static void Main(string[] args)
    {
        try
        {
            var updates = new UpdatePaths(Root);
            FileStream guard;
            try { guard = updates.LaunchLock(); }
            catch (IOException error)
            {
                // Sharing violation means another launcher or the updater owns this copy.
                if ((error.HResult & 0xFFFF) == 32)
                    return;
                throw;
            }
            using (guard)
            {
                updates.EnsureTemp();
                updates.CheckPaths();
                if (File.Exists(updates.Marker("apply")))
                {
                    updates.StartRecovery();
                    return;
                }
                StartDesktop(args);
            }
        }
        catch (Exception error)
        {
            try
            {
                Directory.CreateDirectory(Path.Combine(Root, "logs"));
                File.AppendAllText(Path.Combine(Root, @"logs\desktop.log"),
                    DateTime.Now.ToString("s") + " " + error + Environment.NewLine);
            }
            catch (Exception) { }
            string details = error.Message == "desktop.python_stopped"
                ? Text(Root, "desktop.python_stopped", "Embedded Python stopped unexpectedly. See logs\\desktop.log.")
                : error.Message;
            var direction = ReadLanguage(Root) == "ar" ? MessageBoxOptions.RightAlign | MessageBoxOptions.RtlReading : 0;
            MessageBox.Show(Text(Root, "desktop.launcher_failed",
                    "Could not start TolmachEX. Make sure the full archive was extracted to a writable folder.")
                + "\n\n" + details, "TolmachEX", MessageBoxButtons.OK, MessageBoxIcon.Error,
                MessageBoxDefaultButton.Button1, direction);
        }
    }

    private static void StartDesktop(string[] args)
    {
        string arguments = @"runtime\app\desktop.py";
        bool importData = Path.GetFileNameWithoutExtension(Application.ExecutablePath) == "Import Legacy Data";
        if (importData || (args.Length == 1 && args[0] == "--import-legacy"))
        {
            using (var dialog = new FolderBrowserDialog())
            {
                dialog.Description = Text(Root, "desktop.legacy_picker", "Select the folder of your previous TolmachEX installation");
                dialog.ShowNewFolderButton = false;
                if (dialog.ShowDialog() != DialogResult.OK)
                    return;
                arguments += " --import-legacy \"" + Path.Combine(dialog.SelectedPath, ".") + "\"";
            }
        }
        var start = new ProcessStartInfo(Path.Combine(Root, @"runtime\TolmachEX.Desktop.exe"), arguments);
        start.WorkingDirectory = Root;
        start.UseShellExecute = false;
        start.CreateNoWindow = true;
        using (var child = Process.Start(start))
        {
            child.WaitForExit();
            if (child.ExitCode != 0)
                throw new InvalidOperationException("desktop.python_stopped");
        }
    }
}
