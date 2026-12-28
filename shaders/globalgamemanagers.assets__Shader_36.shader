//////////////////////////////////////////
//
// NOTE: This is *not* a valid shader file
//
///////////////////////////////////////////
Shader "Hidden/TerrainEngine/Details/UniversalPipeline/Vertexlit" {
Properties {

_MainTex ("Main Texture", 2D) = "white" { }

}
SubShader {
 LOD 100
 Tags { "IGNOREPROJECTOR" = "true" "RenderPipeline" = "UniversalPipeline" "RenderType" = "Opaque" "UniversalMaterialType" = "Unlit" }
 Pass {
 Name "TerrainDetailVertex"
  LOD 100
  Tags { "IGNOREPROJECTOR" = "true" "RenderPipeline" = "UniversalPipeline" "RenderType" = "Opaque" "UniversalMaterialType" = "Unlit" }
  GpuProgramID 18668
}
 Pass {
 Name "TerrainDetailVertex - GBuffer"
  LOD 100
  Tags { "IGNOREPROJECTOR" = "true" "LIGHTMODE" = "UniversalGBuffer" "RenderPipeline" = "UniversalPipeline" "RenderType" = "Opaque" "UniversalMaterialType" = "Unlit" }
  GpuProgramID 104492
}
 Pass {
 Name "DepthOnly"
  LOD 100
  Tags { "IGNOREPROJECTOR" = "true" "LIGHTMODE" = "DepthOnly" "RenderPipeline" = "UniversalPipeline" "RenderType" = "Opaque" "UniversalMaterialType" = "Unlit" }
  GpuProgramID 190705
}
 Pass {
 Name "DepthNormals"
  LOD 100
  Tags { "IGNOREPROJECTOR" = "true" "LIGHTMODE" = "DepthNormals" "RenderPipeline" = "UniversalPipeline" "RenderType" = "Opaque" "UniversalMaterialType" = "Unlit" }
  GpuProgramID 241999
}
}
}