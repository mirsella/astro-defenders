//////////////////////////////////////////
//
// NOTE: This is *not* a valid shader file
//
///////////////////////////////////////////
Shader "Hidden/Shadow2DUnshadowSprite" {
Properties {

_MainTex ("Texture", 2D) = "white" { }

_Color ("Tint", Color) = (1,1,1,1)

_ShadowColorMask ("__ShadowColorMask", Float) = 0.0

}
SubShader {
 Tags { "RenderType" = "Transparent" }
 Pass {
 Name "Sprite Unshadow (B) - Stencil: Ref 1, Comp Always, Pass Replace"
  Tags { "RenderType" = "Transparent" }
 ZTest Always
 ZWrite Off
 Cull Off
  GpuProgramID 7867
}
 Pass {
 Name "Sprite Unshadow (B) - Stencil: Ref 0, Comp Always, Pass Replace"
  Tags { "RenderType" = "Transparent" }
 ZTest Always
 ZWrite Off
 Cull Off
  GpuProgramID 97348
}
}
}