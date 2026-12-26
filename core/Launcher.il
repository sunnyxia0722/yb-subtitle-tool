.assembly extern mscorlib
{
  .ver 4:0:0:0
  .publickeytoken = (B7 7A 5C 56 19 34 E0 89)
}
.assembly extern System
{
  .ver 4:0:0:0
  .publickeytoken = (B7 7A 5C 56 19 34 E0 89)
}
.assembly extern System.Windows.Forms
{
  .ver 4:0:0:0
  .publickeytoken = (B7 7A 5C 56 19 34 E0 89)
}
.assembly YBScribeLauncher
{
  .ver 1:0:0:0
}
.module YBScribeLauncher.exe

.class private auto ansi beforefieldinit Launcher extends [mscorlib]System.Object
{
  .method public hidebysig static void Main() cil managed
  {
    .entrypoint
    .maxstack 8
    .locals init (string V_0, string V_1, string V_2)

    call class [mscorlib]System.AppDomain [mscorlib]System.AppDomain::get_CurrentDomain()
    callvirt instance string [mscorlib]System.AppDomain::get_BaseDirectory()
    stloc.0

    ldloc.0
    ldstr "runtime\\python.exe"
    call string [mscorlib]System.IO.Path::Combine(string, string)
    stloc.1

    ldloc.0
    ldstr "core\\internal-gui.py"
    call string [mscorlib]System.IO.Path::Combine(string, string)
    stloc.2

    ldloc.1
    call bool [mscorlib]System.IO.File::Exists(string)
    brfalse SHOW_ERR
    ldloc.2
    call bool [mscorlib]System.IO.File::Exists(string)
    brfalse SHOW_ERR

    newobj instance void [System]System.Diagnostics.ProcessStartInfo::.ctor()
    dup
    ldloc.1
    callvirt instance void [System]System.Diagnostics.ProcessStartInfo::set_FileName(string)
    dup
    ldstr "\""
    ldloc.2
    ldstr "\""
    call string [mscorlib]System.String::Concat(string, string, string)
    callvirt instance void [System]System.Diagnostics.ProcessStartInfo::set_Arguments(string)
    dup
    ldloc.0
    callvirt instance void [System]System.Diagnostics.ProcessStartInfo::set_WorkingDirectory(string)
    dup
    ldc.i4.0
    callvirt instance void [System]System.Diagnostics.ProcessStartInfo::set_UseShellExecute(bool)
    dup
    ldc.i4.1
    callvirt instance void [System]System.Diagnostics.ProcessStartInfo::set_CreateNoWindow(bool)
    dup
    ldc.i4.1
    callvirt instance void [System]System.Diagnostics.ProcessStartInfo::set_WindowStyle(valuetype [System]System.Diagnostics.ProcessWindowStyle)
    call class [System]System.Diagnostics.Process [System]System.Diagnostics.Process::Start(class [System]System.Diagnostics.ProcessStartInfo)
    pop
    ret

  SHOW_ERR:
    ldstr "Bundled Python or core script is missing. Please keep this whole folder intact."
    ldstr "YB Scribe"
    call valuetype [System.Windows.Forms]System.Windows.Forms.DialogResult [System.Windows.Forms]System.Windows.Forms.MessageBox::Show(string, string)
    pop
    ret
  }
}
