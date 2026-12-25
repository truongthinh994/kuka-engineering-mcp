#r @@WOV_SCRIPTING_DLL@@
using Kuka.WorkVisual.Scripting;
using System;
using System.IO;
using System.Linq;
using System.Text;

// Offline code-generation check on a disposable copy. Never saves or deploys.
var folder = Environment.GetEnvironmentVariable("KUKA_MCP_TEMP");
var report = new StreamWriter(Path.Combine(folder, "build_report.tsv"), false, Encoding.UTF8);
void Row(string tag, params object[] values) {
    var data = values.Select(v => Convert.ToBase64String(Encoding.UTF8.GetBytes(Convert.ToString(v) ?? "")));
    report.WriteLine(tag + "\t" + String.Join("\t", data));
}
var cell = Solution.Open(Path.Combine(folder, "input.wvs"), false,
                         missing => Row("missing", Path.GetFileName(missing)));
try {
    int index = 0;
    foreach (var controller in cell.Controllers) {
        index++;
        Row("controller", index, controller.DisplayName, controller.FirmwareVersion);
        try {
            controller.Activate();
            var api = typeof(IScriptingController).GetMethods()
                .FirstOrDefault(m => m.Name == "GenerateCode" && m.GetParameters().Length == 1);
            if (api == null) throw new InvalidOperationException("GenerateCode(bool) API not found.");
            api.Invoke(controller, new object[] { false });
            Row("generated", index, "ok");
        } catch (Exception e) {
            Row("error", index, e.GetBaseException().Message);
        }
    }
    Row("done", index);
} finally {
    report.Dispose();
    if (Solution.IsOpen()) Solution.Close(false);
}
