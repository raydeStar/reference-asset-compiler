// SPDX-License-Identifier: MIT
#include "RACMotionAnimInstance.h"

#include "Animation/AnimMontage.h"
#include "Animation/AnimSequence.h"
#include "Animation/AnimMontageEvaluationState.h"
#include "AnimationRuntime.h"
#include "BonePose.h"
#include "TwoBoneIK.h"

const FName FRACMotionAnimInstanceProxy::Slot(TEXT("DefaultSlot"));

void FRACMotionAnimInstanceProxy::Initialize(UAnimInstance* InAnimInstance)
{
	FAnimInstanceProxy::Initialize(InAnimInstance);
	RegisterSlotNodeWithAnimInstance(Slot);
}

void FRACMotionAnimInstanceProxy::Update(float DeltaSeconds)
{
	// What an anim graph's Slot node reports: the engine queues a montage's sequence notifies
	// per slot and only dispatches them for a slot that is weighted in.
	float Weight = 0.f;
	for (const FMontageEvaluationState& State : GetMontageEvaluationData())
	{
		Weight = FMath::Max(Weight, State.BlendInfo.GetBlendedValue());
	}
	UpdateSlotNodeWeight(Slot, Weight, 1.f);
}

void FRACMotionAnimInstanceProxy::UpdateAnimationNode(const FAnimationUpdateContext& InContext)
{
	UpdateCounter.Increment();
}

void FRACMotionAnimInstanceProxy::PreUpdate(UAnimInstance* InAnimInstance, float DeltaSeconds)
{
	FAnimInstanceProxy::PreUpdate(InAnimInstance, DeltaSeconds);
	const URACMotionAnimInstance* Instance = CastChecked<URACMotionAnimInstance>(InAnimInstance);
	Locomotion = Instance->Locomotion;
	LocomotionTime = Instance->LocomotionTime;
	bIKEnabled = Instance->bIKEnabled;
	IKCurve = Instance->IKCurve;
	IKUpper = Instance->IKUpper;
	IKLower = Instance->IKLower;
	IKEnd = Instance->IKEnd;
	IKOffsetComponent = Instance->IKOffsetComponent;
}

bool FRACMotionAnimInstanceProxy::Evaluate(FPoseContext& Output)
{
	if (Locomotion)
	{
		FAnimationPoseData Data(Output);
		Locomotion->GetAnimationPose(Data, FAnimExtractContext(static_cast<double>(LocomotionTime), false, {}, true));
	}
	else
	{
		Output.ResetToRefPose();
	}

	// The montages in the slot, with their blend weights. A montage blending out is no longer
	// "active" but still carries weight: it is evaluated until its weight reaches zero, as the
	// engine's own slot does, so a stop or an interruption never pops.
	TArray<TPair<UAnimSequenceBase*, const FMontageEvaluationState*>, TInlineAllocator<4>> Weighted;
	float TotalWeight = 0.f;
	for (const FMontageEvaluationState& State : GetMontageEvaluationData())
	{
		const UAnimMontage* Montage = State.Montage.Get();
		if (!Montage || Montage->SlotAnimTracks.Num() == 0 || Montage->SlotAnimTracks[0].AnimTrack.AnimSegments.Num() == 0)
		{
			continue;
		}
		UAnimSequenceBase* Sequence = Montage->SlotAnimTracks[0].AnimTrack.AnimSegments[0].GetAnimReference();
		const float Weight = State.BlendInfo.GetBlendedValue();
		if (Sequence && Weight > ZERO_ANIMWEIGHT_THRESH)
		{
			Weighted.Emplace(Sequence, &State);
			TotalWeight += Weight;
		}
	}

	// The result is the weighted mean of the base pose and the montages: the base keeps whatever
	// weight the montages leave, and montages crossing over (one in, one out) share the slot.
	// Each in-place blend folds one more pose into the running mean, so the order does not matter.
	const float Normalizer = FMath::Max(TotalWeight, 1.f);
	float Accumulated = 1.f - FMath::Min(TotalWeight, 1.f);
	float CurveValue = 0.f;
	float CurveMix = 0.f;
	for (const TPair<UAnimSequenceBase*, const FMontageEvaluationState*>& Entry : Weighted)
	{
		const FMontageEvaluationState& State = *Entry.Value;
		const float Share = State.BlendInfo.GetBlendedValue() / Normalizer;
		FPoseContext MontagePose(Output);
		FAnimationPoseData MontageData(MontagePose);
		// Extracting root motion locks a root-motion clip's root at the component origin:
		// its travel is the movement component's, never the pose's as well.
		Entry.Key->GetAnimationPose(MontageData, FAnimExtractContext(static_cast<double>(State.MontagePosition), true));
		if (!IKCurve.IsNone())
		{
			bool bHas = false;
			const float Value = MontagePose.Curve.Get(IKCurve, bHas, 0.f);
			if (bHas)
			{
				CurveValue = Value;
				CurveMix += Share * Value;
			}
		}
		Accumulated += Share;
		FAnimationPoseData OutData(Output);
		FAnimationRuntime::BlendTwoPosesTogetherInPlace(OutData, MontageData, 1.f - Share / Accumulated);
	}

	const float Alpha = bIKEnabled ? FMath::Clamp(CurveMix, 0.f, 1.f) : 0.f;
	LastCurveValue = CurveValue;
	LastIKAlpha = Alpha;
	if (Alpha <= 0.f || IKOffsetComponent.IsNearlyZero())
	{
		return true;
	}
	const FBoneContainer& Bones = Output.Pose.GetBoneContainer();
	auto Compact = [&Bones](FName Name)
	{
		const int32 MeshIndex = Bones.GetPoseBoneIndexForBoneName(Name);
		return MeshIndex == INDEX_NONE ? FCompactPoseBoneIndex(INDEX_NONE) : Bones.MakeCompactPoseIndex(FMeshPoseBoneIndex(MeshIndex));
	};
	const FCompactPoseBoneIndex Upper = Compact(IKUpper), Lower = Compact(IKLower), End = Compact(IKEnd);
	if (!Upper.IsValid() || !Lower.IsValid() || !End.IsValid())
	{
		return true;
	}
	FCSPose<FCompactPose> ComponentPose;
	ComponentPose.InitPose(Output.Pose);
	FTransform UpperTransform = ComponentPose.GetComponentSpaceTransform(Upper);
	FTransform LowerTransform = ComponentPose.GetComponentSpaceTransform(Lower);
	FTransform EndTransform = ComponentPose.GetComponentSpaceTransform(End);
	const FVector Effector = EndTransform.GetLocation() + Alpha * IKOffsetComponent;
	AnimationCore::SolveTwoBoneIK(UpperTransform, LowerTransform, EndTransform, LowerTransform.GetLocation(), Effector,
		false, 1.0, 1.0);
	TArray<FBoneTransform> Solved;
	Solved.Add(FBoneTransform(Upper, UpperTransform));
	Solved.Add(FBoneTransform(Lower, LowerTransform));
	Solved.Add(FBoneTransform(End, EndTransform));
	ComponentPose.SafeSetCSBoneTransforms(Solved);
	FCSPose<FCompactPose>::ConvertComponentPosesToLocalPoses(ComponentPose, Output.Pose);
	return true;
}

float URACMotionAnimInstance::GetLastIKAlpha() const
{
	return GetProxyOnAnyThread<FRACMotionAnimInstanceProxy>().LastIKAlpha;
}

float URACMotionAnimInstance::GetLastCurveValue() const
{
	return GetProxyOnAnyThread<FRACMotionAnimInstanceProxy>().LastCurveValue;
}

FAnimInstanceProxy* URACMotionAnimInstance::CreateAnimInstanceProxy()
{
	return new FRACMotionAnimInstanceProxy(this);
}

void URACMotionAnimInstance::DestroyAnimInstanceProxy(FAnimInstanceProxy* InProxy)
{
	delete static_cast<FRACMotionAnimInstanceProxy*>(InProxy);
}
