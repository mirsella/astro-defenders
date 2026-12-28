//////////////////////////////////////////
//
// NOTE: This is *not* a valid shader file
//
///////////////////////////////////////////
Shader "Hidden/Sentis/STFT" {
Properties {

}
SubShader {
 Pass {
 ZTest Always
 ZWrite Off
 Cull Off
  GpuProgramID 33305
}
 Pass {
 ZTest Always
 ZWrite Off
 Cull Off
  GpuProgramID 121686
}
}
}