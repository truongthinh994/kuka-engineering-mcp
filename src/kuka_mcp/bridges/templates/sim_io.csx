#r @@SYSTEM_DLL@@
using VisualComponents.Create3D;
using System;
using System.Linq;
using System.Collections.Generic;

// Filled by sim_bridge.render_sim_script with JSON-escaped literals only.
string model = @@ROBOT@@;
string file = @@COMPONENT@@;
string target = @@LAYOUT@@;
bool create = file.Length != 0;
var samples = new string[] { @@SAMPLES@@ };
void Check(bool ok, string error) {
    if (!ok) throw new InvalidOperationException("MCP_FAIL " + error);
}
Check(!Sim.Simulation.IsSimulationRunning(), "Pause Sim first");
if (create) {
    Check(Sim.Components.GetComponentNames().Length == 0 && !Sim.Layout.LayoutModified
        && String.IsNullOrEmpty(Sim.Layout.LocalFilePath), "Use a new, blank layout. Existing work was left intact.");
    Check(!System.IO.File.Exists(target), "Destination exists");
} else {
    Check(String.Equals(Sim.Layout.LocalFilePath, target, StringComparison.OrdinalIgnoreCase),
        "The requested layout must already be active in Sim");
}
var robot = create ? Application.LoadLayout(new Uri(file)).Single() : Application.World.FindComponent(model);
Check(robot != null && robot.Name == model, "Unexpected robot");
var maps = new List<IBooleanSignalMap>();
var ports = new List<int>();
void Bind(string group, int port, string label) {
    var map = robot.FindBehavior(group) as IBooleanSignalMap;
    Check(map != null, "Missing " + group);
    int index = map.GetPortIndex(port);
    if (create) {
        if (index < 0 || map.GetSignal(index) == null) map.CreateSignal(port);
        map.SetPortDescription(port, label);
    }
    index = map.GetPortIndex(port);
    Check(index >= 0 && map.GetPort(index) == port && map.GetSignal(index) != null
        && map.GetPortDescription(port) == label, "Mapping mismatch " + label);
    maps.Add(map);
    ports.Add(port);
}
@@BINDINGS@@
var signals = maps.Select((m, i) => m.GetSignal(m.GetPortIndex(ports[i]))).ToArray();
string Read() {
    string bits = "";
    for (int i = 0; i < signals.Length; i++) {
        // Engine 5.1: GetSignal uses the map index. GetPortValue takes the physical port number.
        object v = maps[i].GetPortValue(ports[i]);
        Check(v is bool && v.Equals(signals[i].Value), "Port readback mismatch " + ports[i]);
        bits += (bool)v ? "1" : "0";
    }
    return bits;
}
void Apply(string bits) {
    for (int i = 0; i < signals.Length; i++) signals[i].Value = bits[i] == '1';
}
string before = Read();
var observations = new List<string>();
if (samples.Length > 0) {
    try {
        foreach (string bits in samples) {
            Apply(bits);
            observations.Add(Read());
        }
    } finally {
        Apply(before);
        Check(Read() == before, "Failed to restore signals");
    }
}
if (create) Sim.Layout.SaveLayout(target);
return "MCP_IO|" + before + "|" + String.Join(",", observations);
