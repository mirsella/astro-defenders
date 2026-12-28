//////////////////////////////////////////
//
// NOTE: This is *not* a valid shader file
//
///////////////////////////////////////////
Shader "Hidden/CoreSRP/CoreCopy" {
Properties {

}
SubShader {
 Pass {
 Name "Copy"
 ZClip Off
 ZTest Off
 ZWrite Off
 Cull Off
  GpuProgramID 10466
}
 Pass {
 Name "CopyMS"
 ZClip Off
 ZTest Off
 ZWrite Off
 Cull Off
  GpuProgramID 128618
}
}
}