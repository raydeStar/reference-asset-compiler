// SPDX-License-Identifier: MIT
#pragma once

#include "CoreMinimal.h"
#include "Components/ActorComponent.h"
#include "RACMotionFiringRule.h"
#include "RACMotionPerformer.generated.h"

class UAnimMontage;
class UAnimSequence;
class URACMotionAnimInstance;

struct FRACMotionFired
{
	FName Name;
	ERACMotionEventKind Kind = ERACMotionEventKind::Gameplay;
	int64 Tick = 0;
	int64 ScheduledTick = 0;
};

struct FRACMotionRelease
{
	FString By;
	int64 Tick = 0;
};

struct FRACMotionExit
{
	FString By;
	int64 Tick = 0;
	bool bContactWasOpen = false;
	bool bPropWasAttached = false;
	bool bIKWasEnabled = false;
};

struct FRACMotionActionRequest
{
	TObjectPtr<UAnimSequence> Sequence = nullptr;
	float BlendIn = 0.f;
	float BlendOut = 0.f;
	/** Warp the root-driven travel so it ends here (world), if within MaxWarpCm of where it would end. */
	TOptional<FVector> WarpTarget;
	float MaxWarpCm = 0.f;
	/** Where the clip's anchor really is, minus where it was authored (world). Zero: as authored. */
	FVector AnchorDisplacement = FVector::ZeroVector;
	/** Attached to the contact's end bone while the contact is held. */
	TObjectPtr<USceneComponent> Prop = nullptr;
};

/**
 * Plays one package clip at a time on a fixed tick and owns everything it opens.
 *
 * A playback started on tick S is at (K - S) / Hz seconds on tick K. Events fire by
 * the package firing rule (FRACMotionFiringRule), once each. A contact attaches the
 * prop and enables the hand IK when it opens; every exit releases both exactly once:
 * the closing event, a cancellation (which takes effect on its own tick and wins over
 * an event due on it), an interruption by another montage, and the end of the clip
 * on tick S + ceil(duration * Hz). Ticks after animation and movement.
 */
UCLASS(ClassGroup = Animation, meta = (BlueprintSpawnableComponent))
class RACMOTIONRUNTIME_API URACMotionPerformer : public UActorComponent
{
	GENERATED_BODY()

public:
	URACMotionPerformer();

	int32 TickHz = 30;
	/** The fixed tick this component is on; the test world advances it by exactly one per frame. */
	int64 TickIndex = 0;

	void SetLocomotion(UAnimSequence* Sequence);
	void RequestAction(const FRACMotionActionRequest& Request);
	void RequestCancel();

	bool IsActionActive() const { return ActiveMontage != nullptr; }
	bool IsContactOpen() const { return bContactOpen; }
	bool IsPropAttached() const;
	bool IsIKEnabled() const;
	int64 GetStartTick() const { return StartTick; }
	int64 GetEndTick() const { return EndTick; }
	UAnimMontage* GetActiveMontage() const { return ActiveMontage; }

	const TArray<FRACMotionFired>& GetFired() const { return Fired; }
	const TArray<FRACMotionRelease>& GetReleases() const { return Releases; }
	const TArray<FRACMotionExit>& GetExits() const { return Exits; }
	const TArray<FString>& GetRefusals() const { return Refusals; }
	TOptional<FVector> GetNaturalEnd() const { return NaturalEnd; }
	bool WasWarpApplied() const { return bWarpApplied; }

	virtual void TickComponent(float DeltaTime, ELevelTick TickType, FActorComponentTickFunction* ThisTickFunction) override;
	virtual void EndPlay(const EEndPlayReason::Type Reason) override;

private:
	void Start(const FRACMotionActionRequest& Request);
	void Release(const FString& By);
	void Finish(const FString& By);
	void OnBlendingOut(UAnimMontage* Montage, bool bInterrupted);
	URACMotionAnimInstance* Anim() const;

	TOptional<FRACMotionActionRequest> PendingAction;
	bool bPendingCancel = false;
	bool bStopping = false;

	UPROPERTY(Transient)
	TObjectPtr<UAnimMontage> ActiveMontage = nullptr;

	UPROPERTY(Transient)
	TObjectPtr<USceneComponent> ActiveProp = nullptr;

	UPROPERTY(Transient)
	TObjectPtr<UAnimSequence> LocomotionSequence = nullptr;

	FName EffectorBone;
	FName OpensEvent;
	FName ClosesEvent;
	bool bContactOpen = false;
	float ActiveBlendOut = 0.f;
	int64 StartTick = 0;
	int64 EndTick = 0;
	TArray<FRACScheduledEvent> Schedule;
	TSet<FName> FiredThisPlay;
	TArray<FRACMotionFired> Fired;
	TArray<FRACMotionRelease> Releases;
	TArray<FRACMotionExit> Exits;
	TArray<FString> Refusals;
	TOptional<FVector> NaturalEnd;
	bool bWarpApplied = false;
};
