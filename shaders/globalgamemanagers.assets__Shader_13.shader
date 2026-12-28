//////////////////////////////////////////
//
// NOTE: This is *not* a valid shader file
//
///////////////////////////////////////////
Shader "Hidden/TerrainEngine/Details/UniversalPipeline/BillboardWavingDoublePass" {
Properties {

_WavingTint ("Fade Color", Color) = (0.7,0.6,0.5,0)

_MainTex ("Base (RGB) Alpha (A)", 2D) = "white" { }

_WaveAndDistance ("Wave and distance", Vector) = (12,3.6,1,1)

_Cutoff ("Cutoff", Float) = 0.5

}
SubShader {
 LOD 200
 Tags { "DisableBatching" = "true" "IGNOREPROJECTOR" = "true" "QUEUE" = "Geometry+200" "RenderPipeline" = "UniversalPipeline" "RenderType" = "GrassBillboard" "UniversalMaterialType" = "SimpleLit" }
 Pass {
 Name "ForwardLit"
  LOD 200
  Tags { "DisableBatching" = "true" "IGNOREPROJECTOR" = "true" "LIGHTMODE" = "UniversalForward" "QUEUE" = "Geometry+200" "RenderPipeline" = "UniversalPipeline" "RenderType" = "GrassBillboard" "UniversalMaterialType" = "SimpleLit" }
 AlphaToMask On
 Cull Off
  GpuProgramID 31561
}
 Pass {
 Name "DepthOnly"
  LOD 200
  Tags { "DisableBatching" = "true" "IGNOREPROJECTOR" = "true" "LIGHTMODE" = "DepthOnly" "QUEUE" = "Geometry+200" "RenderPipeline" = "UniversalPipeline" "RenderType" = "GrassBillboard" "UniversalMaterialType" = "SimpleLit" }
 Cull Off
  GpuProgramID 150916
}
 Pass {
 Name "DepthNormals"
  LOD 200
  Tags { "DisableBatching" = "true" "IGNOREPROJECTOR" = "true" "LIGHTMODE" = "DepthNormals" "QUEUE" = "Geometry+200" "RenderPipeline" = "UniversalPipeline" "RenderType" = "GrassBillboard" "UniversalMaterialType" = "SimpleLit" }
 Cull Off
  GpuProgramID 203662
}
}
}