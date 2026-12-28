//////////////////////////////////////////
//
// NOTE: This is *not* a valid shader file
//
///////////////////////////////////////////
Shader "Hidden/Shadow2DUnshadowGeometry" {
Properties {

_ShadowColorMask ("__ShadowColorMask", Float) = 0.0

}
SubShader {
 Tags { "RenderType" = "Transparent" }
 Pass {
 Name "Geometry Unshadow (0) - Stencil: Ref 1, Comp Always, Pass Replace"
  Tags { "RenderType" = "Transparent" }
 ZTest Always
 ZWrite Off
 Cull Off
  GpuProgramID 8314
}
 Pass {
 Name "Geometry Unshadow (B) - Stencil: Ref 0, Comp Always, Pass Replace"
  Tags { "RenderType" = "Transparent" }
 ZTest Always
 ZWrite Off
 Cull Off
  GpuProgramID 74097
}
}
}