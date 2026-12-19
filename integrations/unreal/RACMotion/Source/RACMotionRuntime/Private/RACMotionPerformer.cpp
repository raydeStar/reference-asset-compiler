// SPDX-License-Identifier: MIT
#include "RACMotionPerformer.h"

#include "Animation/AnimMontage.h"
#include "Animation/AnimSequence.h"
#include "Components/SkeletalMeshComponent.h"
#include "GameFramework/Character.h"
#include "MotionWarpingComponent.h"
#include "RACMotionAnimInstance.h"
#include "RACMotionClipData.h"
#include "RootMotionModifier_SkewWarp.h"

static const FName WarpTargetName(TEXT("RACMotionWarp"));

URACMotionPerformer::URACMotionPerformer()
{
	PrimaryComponentTick.bCanEverTick = true;
	PrimaryComponentTick.bStartWithTickEnabled = true;
	// After animation and movement: a playback started on tick S is at time 0 on S.
	PrimaryComponentTick.TickGroup = TG_PostUpdateWork;
}

URACMotionAnimInstance* URACMotionPerformer::Anim() const
{
	const ACharacter* Character = Cast<ACharacter>(GetOwner());
	return Character && Character->GetMesh() ? Cast<URACMotionAnimInstance>(Character->GetMesh()->GetAnimInstance()) : nullptr;
}

void URACMotionPerformer::SetLocomotion(UAnimSequence* Sequence)
{
	LocomotionSequence = Sequence;
	if (URACMotionAnimInstance* Instance = Anim())
	{
		Instance->Locomotion = Sequence;
		Instance->LocomotionTime = 0.f;
	}
}

void URACMotionPerformer::RequestAction(const FRACMotionActionRequest& Request)
{
	PendingAction = Request;
}

void URACMotionPerformer::RequestCancel()
{
	bPendingCancel = true;
}

bool URACMotionPerformer::IsPropAttached() const
{
	const ACharacter* Character = Cast<ACharacter>(GetOwner());
	return ActiveProp && Character && ActiveProp->GetAttachParent() == Character->GetMesh();
}

bool URACMotionPerformer::IsIKEnabled() const
{
	const URACMotionAnimInstance* Instance = Anim();
	return Instance && Instance->bIKEnabled;
}

void URACMotionPerformer::TickComponent(float DeltaTime, ELevelTick TickType, FActorComponentTickFunction* ThisTickFunction)
{
	Super::TickComponent(DeltaTime, TickType, ThisTickFunction);
	URACMotionAnimInstance* Instance = Anim();
	if (Instance && LocomotionSequence)
	{
		const float Length = LocomotionSequence->GetPlayLength();
		Instance->LocomotionTime = Length > 0.f ? FMath::Fmod(Instance->LocomotionTime + DeltaTime, Length) : 0.f;
	}
	if (bPendingCancel)
	{
		bPendingCancel = false;
		if (ActiveMontage)
		{
			// The cancellation takes effect on this tick and wins over an event due on it.
			Finish(TEXT("cancel"));
		}
	}
	if (PendingAction.IsSet())
	{
		const FRACMotionActionRequest Request = PendingAction.GetValue();
		PendingAction.Reset();
		if (ActiveMontage)
		{
			Refusals.Add(TEXT("an action is already playing"));
		}
		else
		{
			Start(Request);
		}
	}
	if (ActiveMontage)
	{
		for (const FRACScheduledEvent& Event : Schedule)
		{
			if (Event.Tick > TickIndex || FiredThisPlay.Contains(Event.Name))
			{
				continue;
			}
			FiredThisPlay.Add(Event.Name);
			Fired.Add({Event.Name, Event.Kind, TickIndex, Event.Tick});
			if (Event.Kind == ERACMotionEventKind::ContactOpen && Event.Name == OpensEvent && !bContactOpen)
			{
				bContactOpen = true;
				const ACharacter* Character = Cast<ACharacter>(GetOwner());
				if (ActiveProp && Character)
				{
					ActiveProp->AttachToComponent(Character->GetMesh(), FAttachmentTransformRules::KeepWorldTransform, EffectorBone);
				}
			}
			else if (Event.Kind == ERACMotionEventKind::ContactClose && Event.Name == ClosesEvent && bContactOpen)
			{
				Release(TEXT("event:") + Event.Name.ToString());
			}
		}
		if (TickIndex >= EndTick)
		{
			Finish(TEXT("end"));
		}
	}
	++TickIndex;
}

void URACMotionPerformer::Start(const FRACMotionActionRequest& Request)
{
	URACMotionAnimInstance* Instance = Anim();
	ACharacter* Character = Cast<ACharacter>(GetOwner());
	if (!Instance || !Character || !Request.Sequence)
	{
		Refusals.Add(TEXT("no anim instance, character or clip"));
		return;
	}
	const URACMotionClipData* Data = Request.Sequence->GetAssetUserData<URACMotionClipData>();
	if (!Data || Data->FpsNumerator <= 0 || Data->FpsDenominator <= 0 || Data->Frames < 2)
	{
		Refusals.Add(TEXT("the clip carries no package data; it was not imported from a motion package"));
		return;
	}
	ActiveProp = Request.Prop;
	ActiveBlendOut = Request.BlendOut;
	StartTick = TickIndex;
	// The clip lasts (frames - 1) / fps seconds exactly.
	EndTick = FRACMotionFiringRule::FireTick(int64(Data->Frames - 1) * Data->FpsDenominator, Data->FpsNumerator, TickHz, StartTick);
	FiredThisPlay.Reset();
	bContactOpen = false;
	bWarpApplied = false;
	NaturalEnd.Reset();
	OpensEvent = NAME_None;
	ClosesEvent = NAME_None;
	EffectorBone = NAME_None;
	const FRACMotionContact* Contact = Data->Contacts.Num() > 0 ? &Data->Contacts[0] : nullptr;
	if (Contact && Contact->Chain.Num() != 3)
	{
		Refusals.Add(TEXT("the clip's contact does not name a three-bone chain"));
		return;
	}
	if (Contact)
	{
		OpensEvent = Contact->OpensEvent;
		ClosesEvent = Contact->ClosesEvent;
		EffectorBone = Contact->Chain[2];
	}
	Schedule = FRACMotionFiringRule::Schedule(Request.Sequence, TickHz, StartTick);
	const float Length = Request.Sequence->GetPlayLength();
	if (Request.WarpTarget.IsSet())
	{
		if (Data->RootMotion != ERACRootMotionPolicy::RootDriven)
		{
			Refusals.Add(TEXT("warp refused: an in-place clip has no root travel to warp"));
		}
		else
		{
			const FTransform Travel = UMotionWarpingUtilities::ExtractRootMotionFromAnimation(Request.Sequence, 0.f, Length);
			const FVector World = Character->GetMesh()->GetComponentTransform().TransformVectorNoScale(Travel.GetLocation());
			const FVector Feet = Character->GetActorLocation();
			NaturalEnd = FVector(Feet.X + World.X, Feet.Y + World.Y, Feet.Z);
			const FVector Target = Request.WarpTarget.GetValue();
			const double Miss = FVector::Dist2D(NaturalEnd.GetValue(), Target);
			if (Miss > Request.MaxWarpCm)
			{
				Refusals.Add(FString::Printf(TEXT("warp refused: the target is %.1f cm from where the clip ends; the bound is %.1f cm"),
					Miss, Request.MaxWarpCm));
			}
			else if (UMotionWarpingComponent* Warping = Character->FindComponentByClass<UMotionWarpingComponent>())
			{
				Warping->AddOrUpdateWarpTargetFromLocation(WarpTargetName, FVector(Target.X, Target.Y,
					Character->GetActorLocation().Z - Character->GetSimpleCollisionHalfHeight()));
				bWarpApplied = true;
			}
		}
	}
	bStopping = false;
	ActiveMontage = Instance->PlaySlotAnimationAsDynamicMontage(Request.Sequence, FRACMotionAnimInstanceProxy::Slot, Request.BlendIn,
		Request.BlendOut, 1.f, 1, -1.f, 0.f);
	if (!ActiveMontage)
	{
		Refusals.Add(TEXT("the montage did not start"));
		return;
	}
	FOnMontageBlendingOutStarted BlendingOut;
	BlendingOut.BindUObject(this, &URACMotionPerformer::OnBlendingOut);
	Instance->Montage_SetBlendingOutDelegate(BlendingOut, ActiveMontage);
	if (bWarpApplied)
	{
		UMotionWarpingComponent* Warping = Character->FindComponentByClass<UMotionWarpingComponent>();
		URootMotionModifier_SkewWarp::AddRootMotionModifierSkewWarp(Warping, ActiveMontage, 0.f, Length, WarpTargetName,
			EWarpPointAnimProvider::None, FTransform::Identity, NAME_None, true, true, false);
	}
	Instance->bIKEnabled = Contact && !Request.AnchorDisplacement.IsNearlyZero();
	Instance->IKCurve = Contact ? Contact->WeightCurve : NAME_None;
	Instance->IKUpper = Contact ? Contact->Chain[0] : NAME_None;
	Instance->IKLower = Contact ? Contact->Chain[1] : NAME_None;
	Instance->IKEnd = Contact ? Contact->Chain[2] : NAME_None;
	Instance->IKOffsetComponent = Character->GetMesh()->GetComponentTransform().InverseTransformVectorNoScale(Request.AnchorDisplacement);
}

void URACMotionPerformer::OnBlendingOut(UAnimMontage* Montage, bool bInterrupted)
{
	// Another montage took the slot: the action is over now, not when it finishes blending.
	if (bInterrupted && !bStopping && Montage && Montage == ActiveMontage)
	{
		Finish(TEXT("interrupted"));
	}
}

void URACMotionPerformer::Release(const FString& By)
{
	const bool bWasAttached = IsPropAttached();
	if (bWasAttached)
	{
		ActiveProp->DetachFromComponent(FDetachmentTransformRules::KeepWorldTransform);
	}
	if (bContactOpen || bWasAttached)
	{
		Releases.Add({By, TickIndex});
	}
	bContactOpen = false;
}

void URACMotionPerformer::Finish(const FString& By)
{
	FRACMotionExit& Exit = Exits.AddDefaulted_GetRef();
	Exit.By = By;
	Exit.Tick = TickIndex;
	Exit.bContactWasOpen = bContactOpen;
	Exit.bPropWasAttached = IsPropAttached();
	Exit.bIKWasEnabled = IsIKEnabled();
	Release(By);
	URACMotionAnimInstance* Instance = Anim();
	if (Instance)
	{
		Instance->bIKEnabled = false;
		Instance->IKOffsetComponent = FVector::ZeroVector;
	}
	if (bWarpApplied)
	{
		if (const ACharacter* Character = Cast<ACharacter>(GetOwner()))
		{
			if (UMotionWarpingComponent* Warping = Character->FindComponentByClass<UMotionWarpingComponent>())
			{
				Warping->RemoveWarpTarget(WarpTargetName);
			}
		}
	}
	UAnimMontage* Ending = ActiveMontage;
	ActiveMontage = nullptr;
	Schedule.Reset();
	FiredThisPlay.Reset();
	if (By == TEXT("cancel") && Instance && Ending)
	{
		bStopping = true;
		Instance->Montage_Stop(ActiveBlendOut, Ending);
		bStopping = false;
	}
}

void URACMotionPerformer::EndPlay(const EEndPlayReason::Type Reason)
{
	if (ActiveMontage)
	{
		Finish(TEXT("end-play"));
	}
	Super::EndPlay(Reason);
}
