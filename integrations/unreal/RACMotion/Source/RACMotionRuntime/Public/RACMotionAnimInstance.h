// SPDX-License-Identifier: MIT
#pragma once

#include "CoreMinimal.h"
#include "Animation/AnimInstance.h"
#include "Animation/AnimInstanceProxy.h"
#include "RACMotionAnimInstance.generated.h"

class UAnimSequence;

/**
 * Evaluates, without an animation blueprint: an in-place locomotion clip, every active
 * montage blended over it by its blend weight (sampled with root motion extracted, so a
 * root-driven clip's root stays at the component origin and its travel goes to the
 * movement component once), then a two-bone hand IK whose weight is the clip's own
 * contact curve, gated by the performer.
 */
USTRUCT()
struct RACMOTIONRUNTIME_API FRACMotionAnimInstanceProxy : public FAnimInstanceProxy
{
	GENERATED_BODY()

	FRACMotionAnimInstanceProxy() = default;
	explicit FRACMotionAnimInstanceProxy(UAnimInstance* Instance) : FAnimInstanceProxy(Instance) {}

	virtual void Initialize(UAnimInstance* InAnimInstance) override;
	virtual void PreUpdate(UAnimInstance* InAnimInstance, float DeltaSeconds) override;
	virtual void Update(float DeltaSeconds) override;
	virtual bool Evaluate(FPoseContext& Output) override;

protected:
	/**
	 * There is no node graph, so count the update as the engine's single-node proxy does. Without
	 * it the mesh believes the instance was never updated and re-ticks it at zero time before
	 * evaluating, every frame, which resets the notify queue before the engine dispatches it.
	 */
	virtual void UpdateAnimationNode(const FAnimationUpdateContext& InContext) override;

public:

	/** The one montage slot this graph plays; registered like a slot node so slot notifies reach the engine. */
	static const FName Slot;

	TObjectPtr<UAnimSequence> Locomotion = nullptr;
	float LocomotionTime = 0.f;
	bool bIKEnabled = false;
	FName IKCurve;
	FName IKUpper;
	FName IKLower;
	FName IKEnd;
	FVector IKOffsetComponent = FVector::ZeroVector;
	float LastIKAlpha = 0.f;
	float LastCurveValue = 0.f;
};

UCLASS(Transient, NotBlueprintable)
class RACMOTIONRUNTIME_API URACMotionAnimInstance : public UAnimInstance
{
	GENERATED_BODY()

public:
	UPROPERTY(Transient)
	TObjectPtr<UAnimSequence> Locomotion = nullptr;

	float LocomotionTime = 0.f;
	bool bIKEnabled = false;
	FName IKCurve;
	FName IKUpper;
	FName IKLower;
	FName IKEnd;
	/** Where the real anchor is, relative to where the clip was authored, in component space. */
	FVector IKOffsetComponent = FVector::ZeroVector;

	float GetLastIKAlpha() const;
	float GetLastCurveValue() const;

protected:
	virtual FAnimInstanceProxy* CreateAnimInstanceProxy() override;
	virtual void DestroyAnimInstanceProxy(FAnimInstanceProxy* InProxy) override;
};
