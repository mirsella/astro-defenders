//////////////////////////////////////////
//
// NOTE: This is *not* a valid shader file
//
///////////////////////////////////////////
Shader "Hidden/Universal/HDRDebugView" {
Properties {

}
SubShader {
 Tags { "RenderPipeline" = "UniversalPipeline" }
 Pass {
  Tags { "RenderPipeline" = "UniversalPipeline" }
 ZClip Off
 ZTest Always
 ZWrite Off
 Cull Off
  GpuProgramID 26452
}
 Pass {
  Tags { "RenderPipeline" = "UniversalPipeline" }
 ZClip Off
 ZTest Always
 ZWrite Off
 Cull Off
  GpuProgramID 122997
}
}
}