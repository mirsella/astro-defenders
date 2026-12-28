//////////////////////////////////////////
//
// NOTE: This is *not* a valid shader file
//
///////////////////////////////////////////
Shader "Hidden/TerrainEngine/Details/UniversalPipeline/WavingDoublePass" {
Properties {

_WavingTint ("Fade Color", Color) = (0.7,0.6,0.5,0)

_MainTex ("Base (RGB) Alpha (A)", 2D) = "white" { }

_WaveAndDistance ("Wave and distance", Vector) = (12,3.6,1,1)

_Cutoff ("Cutoff", Float) = 0.5

}
SubShader {
 LOD 200
 Tags { "DisableBatching" = "true" "IGNOREPROJECTOR" = "true" "QUEUE" = "Geometry+200" "RenderPipeline" = "UniversalPipeline" "RenderType" = "Grass" "UniversalMaterialType" = "SimpleLit" }
 Pass {
 Name "ForwardLit"
  LOD 200
  Tags { "DisableBatching" = "true" "IGNOREPROJECTOR" = "true" "LIGHTMODE" = "UniversalForward" "QUEUE" = "Geometry+200" "RenderPipeline" = "UniversalPipeline" "RenderType" = "Grass" "UniversalMaterialType" = "SimpleLit" }
 AlphaToMask On
 Cull Off
  GpuProgramID 14527
}
 Pass {
 Name "DepthOnly"
  LOD 200
  Tags { "DisableBatching" = "true" "IGNOREPROJECTOR" = "true" "LIGHTMODE" = "DepthOnly" "QUEUE" = "Geometry+200" "RenderPipeline" = "UniversalPipeline" "RenderType" = "Grass" "UniversalMaterialType" = "SimpleLit" }
 Cull Off
  GpuProgramID 192680
}
 Pass {
 Name "DepthNormalsOnly"
  LOD 200
  Tags { "DisableBatching" = "true" "IGNOREPROJECTOR" = "true" "LIGHTMODE" = "DepthNormalsOnly" "QUEUE" = "Geometry+200" "RenderPipeline" = "UniversalPipeline" "RenderType" = "Grass" "UniversalMaterialType" = "SimpleLit" }
 Cull Off
  GpuProgramID 208828
}
}
}