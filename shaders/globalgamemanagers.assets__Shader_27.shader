//////////////////////////////////////////
//
// NOTE: This is *not* a valid shader file
//
///////////////////////////////////////////
Shader "Hidden/ShadowProjected2D" {
Properties {

_ShadowColorMask ("__ShadowColorMask", Float) = 0.0

}
SubShader {
 Tags { "RenderType" = "Transparent" }
 Pass {
 Name "Projected Shadow (R)"
  Tags { "RenderType" = "Transparent" }
 ZTest Always
 ZWrite Off
 Cull Off
  GpuProgramID 13255
}
 Pass {
 Name "Projected Unshadow (G) - Stencil: Ref 1, Comp Eq, Pass Keep"
  Tags { "RenderType" = "Transparent" }
 ZTest Always
 ZWrite Off
 Cull Off
  GpuProgramID 83400
}
}
}