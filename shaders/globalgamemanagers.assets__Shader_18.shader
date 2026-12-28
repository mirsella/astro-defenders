//////////////////////////////////////////
//
// NOTE: This is *not* a valid shader file
//
///////////////////////////////////////////
Shader "Hidden/Shadow2DShadowSprite" {
Properties {

_MainTex ("Texture", 2D) = "white" { }

_Color ("Tint", Color) = (1,1,1,1)

_ShadowColorMask ("__ShadowColorMask", Float) = 1.0

}
SubShader {
 Tags { "RenderType" = "Opaque" }
 Pass {
 Name "Draw Sprite Shadow (R)"
  Tags { "RenderType" = "Opaque" }
 ZTest Always
 ZWrite Off
 Cull Off
  GpuProgramID 48540
}
}
}