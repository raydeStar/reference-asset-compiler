// Shared by the live pages: how MediaPipe's 52 ARKit-style expressions map onto a face rig's OpenXR
// (XR_ANDROID_face_tracking) face shapes, subject's own sides.
export const MAP={
 browDownLeft:['brow_lowerer_l'],browDownRight:['brow_lowerer_r'],browInnerUp:['inner_brow_raiser_l','inner_brow_raiser_r'],
 browOuterUpLeft:['outer_brow_raiser_l'],browOuterUpRight:['outer_brow_raiser_r'],cheekPuff:['cheek_puff_l','cheek_puff_r'],
 cheekSquintLeft:['cheek_raiser_l'],cheekSquintRight:['cheek_raiser_r'],eyeBlinkLeft:['eyes_closed_l'],eyeBlinkRight:['eyes_closed_r'],
 eyeLookDownLeft:['eyes_look_down_l'],eyeLookDownRight:['eyes_look_down_r'],eyeLookUpLeft:['eyes_look_up_l'],eyeLookUpRight:['eyes_look_up_r'],
 eyeLookInLeft:['eyes_look_right_l'],eyeLookInRight:['eyes_look_left_r'],eyeLookOutLeft:['eyes_look_left_l'],eyeLookOutRight:['eyes_look_right_r'],
 eyeSquintLeft:['lid_tightener_l'],eyeSquintRight:['lid_tightener_r'],eyeWideLeft:['upper_lid_raiser_l'],eyeWideRight:['upper_lid_raiser_r'],
 jawForward:['jaw_thrust'],jawLeft:['jaw_sideways_left'],jawRight:['jaw_sideways_right'],jawOpen:['jaw_drop'],mouthClose:['lips_toward'],
 mouthDimpleLeft:['dimpler_l'],mouthDimpleRight:['dimpler_r'],mouthFrownLeft:['lip_corner_depressor_l'],mouthFrownRight:['lip_corner_depressor_r'],
 mouthFunnel:['lip_funneler_lb','lip_funneler_lt','lip_funneler_rb','lip_funneler_rt'],mouthLeft:['mouth_left'],mouthRight:['mouth_right'],
 mouthLowerDownLeft:['lower_lip_depressor_l'],mouthLowerDownRight:['lower_lip_depressor_r'],mouthPressLeft:['lip_pressor_l'],mouthPressRight:['lip_pressor_r'],
 mouthPucker:['lip_pucker_l','lip_pucker_r'],mouthRollLower:['lip_suck_lb','lip_suck_rb'],mouthRollUpper:['lip_suck_lt','lip_suck_rt'],
 mouthShrugLower:['chin_raiser_b'],mouthShrugUpper:['chin_raiser_t'],mouthSmileLeft:['lip_corner_puller_l'],mouthSmileRight:['lip_corner_puller_r'],
 mouthStretchLeft:['lip_stretcher_l'],mouthStretchRight:['lip_stretcher_r'],mouthUpperUpLeft:['upper_lip_raiser_l'],mouthUpperUpRight:['upper_lip_raiser_r'],
 noseSneerLeft:['nose_wrinkler_l'],noseSneerRight:['nose_wrinkler_r'],tongueOut:['tongue_out'],
};
// Mirror: his left follows your right, like a mirror image.
export const flip=n=>n.replace(/_(l|r)$/,(m,s)=>s==='l'?'_r':'_l').replace(/_(l|r)([bt])$/,(m,s,t)=>(s==='l'?'_r':'_l')+t)
 .replace(/left|right/g,w=>w==='left'?'right':'left');
export const GAZE=/^eyes_look_/;
// Lip shapes past full strength press the lips through the teeth, so they stop at 1.
export const LIPS=/^(lip|lips_|mouth_|lower_lip|upper_lip)/;
// MediaPipe reports no tongue. Out alone reads as an open mouth from the front (face_tongue.POSE).
export const TONGUE={tongue_out:1.7,tongue_down:.6,jaw_drop:.5};
