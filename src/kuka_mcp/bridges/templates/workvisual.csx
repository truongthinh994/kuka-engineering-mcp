#r @@WOV_SCRIPTING_DLL@@
#r @@WOV_FIELDBUS_DLL@@
using Kuka.WorkVisual.Scripting;
using Kuka.WorkVisual.Scripting.FieldbusConfiguration;
using System;
using System.IO;
using System.Linq;
using System.Text;

// Called only in a private temporary directory with a disposable input.wvs.
// No online scripting extensions, project saves or calls to a controller.
var folder = Environment.GetEnvironmentVariable("KUKA_MCP_TEMP");
var report = new StreamWriter(Path.Combine(folder, "report.tsv"), false, Encoding.UTF8);
void Row(string tag, params object[] values) {
    var data = values.Select(v => Convert.ToBase64String(Encoding.UTF8.GetBytes(Convert.ToString(v) ?? "")));
    report.WriteLine(tag + "\t" + String.Join("\t", data));
}
var cell = Solution.Open(Path.Combine(folder, "input.wvs"), false,
                         missing => Row("missing", Path.GetFileName(missing)));
try {
    Row("cell", cell.DisplayName, Solution.GetVersion());
    int index = 0;
    int chars = 0;
    foreach (var controller in cell.Controllers) {
        index++;
        Row("controller", index, controller.DisplayName, controller.FirmwareVersion);
        foreach (var m in controller.Machines) Row("machine", m.DisplayName, m.OriginalName);
        foreach (var opt in controller.Options) Row("option", opt.Name, opt.Version);
        try {
            // Select the current controller in the local project model for the fieldbus API.
            controller.Activate();
            foreach (var bus in controller.GetFieldbusConfiguration().GetCommunicationDtms())
                Row("bus", bus.DisplayName);
            controller.GetIoConnections().ExportXml(Path.Combine(folder, "io" + index + ".xml"));
        } catch (Exception e) { Row("warning", "I/O: " + e.Message); }

        try {
            var files = controller.FileSystem.GetFiles(SearchOption.AllDirectories);
            foreach (var f in files) {
                var key = f.FullName.Replace('\\', '/');
                var ext = Path.GetExtension(key).ToLowerInvariant();
                if (!(ext == ".src" || ext == ".dat" || ext == ".sub")) continue;
                if (key.IndexOf("/KRC/", StringComparison.OrdinalIgnoreCase) < 0 &&
                    !key.StartsWith("KRC/", StringComparison.OrdinalIgnoreCase) &&
                    key.IndexOf("/Program/", StringComparison.OrdinalIgnoreCase) < 0) continue;
                Row("file", key);
                if (chars >= 12000000) continue;
                try {
                    var source = f.ReadAllText();
                    if (source.Length <= 2000000) {
                        chars += source.Length;
                        Row("source", key, source);
                    } else Row("warning", "Oversized KRL file: " + key);
                } catch (Exception e) { Row("warning", key + ": " + e.Message); }
            }
        } catch (Exception e) { Row("warning", "KRL: " + e.Message); }
    }
    if (chars >= 12000000) Row("warning", "Partial KRL snapshot (12M character limit)");
    Row("done", index);
} finally {
    report.Dispose();
    Solution.Close(false);
}
