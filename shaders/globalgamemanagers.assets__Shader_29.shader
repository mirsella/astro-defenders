//////////////////////////////////////////
//
// NOTE: This is *not* a valid shader file
//
///////////////////////////////////////////
Shader "Hidden/Universal/CoreBlitColorAndDepth" {
Properties {

}
SubShader {
 Tags { "RenderPipeline" = "UniversalPipeline" }
 Pass {
 Name "ColorOnly"
  Tags { "RenderPipeline" = "UniversalPipeline" }
 ZTest Always
 ZWrite Off
 Cull Off
  GpuProgramID 1779
}
 Pass {
 Name "ColorAndDepth"
  Tags { "RenderPipeline" = "UniversalPipeline" }
 ZTest Always
 Cull Off
  GpuProgramID 127415
}
 Pass {
 Name "DepthOnly"
  Tags { "RenderPipeline" = "UniversalPipeline" }
 ZTest Always
 Cull Off
  GpuProgramID 189653
}
}
}