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

    private static Dictionary<string, object> ReadJson(string relativePath)
    {
        try
        {
            return Json.Deserialize<Dictionary<string, object>>(File.ReadAllText(Path.Combine(Root, relativePath)))
                ?? new Dictionary<string, object>();
        }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        catch (ArgumentException) { }
        catch (InvalidOperationException) { }
        return new Dictionary<string, object>();
    }

    private static readonly string Language = ReadLanguage();
    private static readonly Dictionary<string, object> English = Catalog("en");
    private static readonly Dictionary<string, object> Selected = Language == "en" ? English : Catalog(Language);

    private static string ReadLanguage()
    {
        object value;
        if (ReadJson(@"config\preferences.json").TryGetValue("interfaceLanguage", out value)
            && Array.IndexOf(Languages, value as string) >= 0)
            return (string)value;
        return "en";
    }

    private static Dictionary<string, object> Catalog(string language)
    {
        return ReadJson(@"runtime\app\src\static\locales\" + language + ".json");
    }

    private static string Text(string key, string fallback)
    {
        object value;
        if (Selected.TryGetValue(key, out value) && value is string)
            return (string)value;
        if (English.TryGetValue(key, out value) && value is string)
            return (string)value;
        return fallback;
    }

    [STAThread]
    private static void Main(string[] args)
    {
        try
        {
            string arguments = @"runtime\app\desktop.py";
            bool importData = Path.GetFileNameWithoutExtension(Application.ExecutablePath) == "Import Legacy Data";
            if (importData || (args.Length == 1 && args[0] == "--import-legacy"))
            {
                using (var dialog = new FolderBrowserDialog())
                {
                    dialog.Description = Text("desktop.legacy_picker", "Select the folder of your previous TolmachEX installation");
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
                ? Text("desktop.python_stopped", "Embedded Python stopped unexpectedly. See logs\\desktop.log.")
                : error.Message;
            var direction = Language == "ar" ? MessageBoxOptions.RightAlign | MessageBoxOptions.RtlReading : 0;
            MessageBox.Show(Text("desktop.launcher_failed",
                    "Could not start TolmachEX. Make sure the full archive was extracted to a writable folder.")
                + "\n\n" + details, "TolmachEX", MessageBoxButtons.OK, MessageBoxIcon.Error,
                MessageBoxDefaultButton.Button1, direction);
        }
    }
}
