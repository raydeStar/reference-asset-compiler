// SPDX-License-Identifier: MIT
//
// Headless engine tests for clips imported from a framewright.motion-package/1.
// Each test runs at fixed 30, 60 and 120 Hz ticks in a game world with no rendering
// and writes a JSON trace per rate to -RACMotionTraceDir=<dir>. The tick on which the
// engine's own notify fired is recorded beside the firing rule's tick, as evidence only.

#include "Animation/AnimMontage.h"
#include "Animation/AnimSequence.h"
#include "Components/SkeletalMeshComponent.h"
#include "Dom/JsonObject.h"
#include "Engine/World.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "Misc/AutomationTest.h"
#include "MotionWarpingComponent.h"
#include "RACMotionAnimInstance.h"
#include "RACMotionCharacter.h"
#include "RACMotionClipData.h"
#include "RACMotionEventNotify.h"
#include "RACMotionFiringRule.h"
#include "RACMotionPerformer.h"
#include "RACMotionTestWorld.h"

using namespace RACMotionTrace;

namespace
{
	constexpr EAutomationTestFlags Flags = EAutomationTestFlags::EditorContext | EAutomationTestFlags::EngineFilter;
	const int32 Rates[] = {30, 60, 120};
	const FName Root(TEXT("root"));
	const FName Hips(TEXT("DEF-hips"));

	FString KindName(ERACMotionEventKind Kind)
	{
		switch (Kind)
		{
		case ERACMotionEventKind::Audio: return TEXT("audio");
		case ERACMotionEventKind::Fx: return TEXT("fx");
		case ERACMotionEventKind::ContactOpen: return TEXT("contact_open");
		case ERACMotionEventKind::ContactClose: return TEXT("contact_close");
		default: return TEXT("gameplay");
		}
	}

	/** Records the tick on which the engine's own notify fired, for comparison only. */
	struct FNativeNotifies
	{
		TArray<TPair<FName, int64>> Fired;
		explicit FNativeNotifies(const URACMotionPerformer* Performer)
		{
			URACMotionEventNotify::Observer() = [this, Performer](const URACMotionEventNotify& Notify, USkeletalMeshComponent*)
			{
				Fired.Add({Notify.EventName, Performer->TickIndex});
			};
		}
		~FNativeNotifies() { URACMotionEventNotify::Observer() = nullptr; }
	};

	/** One playback's facts, in the shape scripts/ue5/motion_trace_check.py compares with the reference rule. */
	TSharedRef<FJsonObject> Playback(const URACMotionPerformer* Performer, const FNativeNotifies& Native, int32 FirstFired,
		int32 FirstRelease, int32 FirstExit)
	{
		TSharedRef<FJsonObject> Out = MakeShared<FJsonObject>();
		Out->SetNumberField(TEXT("start_tick"), Performer->GetStartTick());
		Out->SetNumberField(TEXT("end_tick"), Performer->GetEndTick());
		TArray<TSharedPtr<FJsonValue>> Fired, NativeFired, Releases, Exits;
		for (int32 i = FirstFired; i < Performer->GetFired().Num(); ++i)
		{
			const FRACMotionFired& Item = Performer->GetFired()[i];
			TSharedRef<FJsonObject> Entry = MakeShared<FJsonObject>();
			Entry->SetStringField(TEXT("name"), Item.Name.ToString());
			Entry->SetStringField(TEXT("kind"), KindName(Item.Kind));
			Entry->SetNumberField(TEXT("tick"), Item.Tick);
			Entry->SetNumberField(TEXT("scheduled_tick"), Item.ScheduledTick);
			Fired.Add(MakeShared<FJsonValueObject>(Entry));
		}
		for (const TPair<FName, int64>& Item : Native.Fired)
		{
			TSharedRef<FJsonObject> Entry = MakeShared<FJsonObject>();
			Entry->SetStringField(TEXT("name"), Item.Key.ToString());
			Entry->SetNumberField(TEXT("tick"), Item.Value);
			NativeFired.Add(MakeShared<FJsonValueObject>(Entry));
		}
		for (int32 i = FirstRelease; i < Performer->GetReleases().Num(); ++i)
		{
			TSharedRef<FJsonObject> Entry = MakeShared<FJsonObject>();
			Entry->SetStringField(TEXT("by"), Performer->GetReleases()[i].By);
			Entry->SetNumberField(TEXT("tick"), Performer->GetReleases()[i].Tick);
			Releases.Add(MakeShared<FJsonValueObject>(Entry));
		}
		for (int32 i = FirstExit; i < Performer->GetExits().Num(); ++i)
		{
			const FRACMotionExit& Exit = Performer->GetExits()[i];
			TSharedRef<FJsonObject> Entry = MakeShared<FJsonObject>();
			Entry->SetStringField(TEXT("by"), Exit.By);
			Entry->SetNumberField(TEXT("tick"), Exit.Tick);
			Entry->SetBoolField(TEXT("contact_was_open"), Exit.bContactWasOpen);
			Entry->SetBoolField(TEXT("prop_was_attached"), Exit.bPropWasAttached);
			Entry->SetBoolField(TEXT("ik_was_enabled"), Exit.bIKWasEnabled);
			Exits.Add(MakeShared<FJsonValueObject>(Entry));
		}
		Out->SetArrayField(TEXT("fired"), Fired);
		Out->SetArrayField(TEXT("engine_notifies"), NativeFired);
		Out->SetArrayField(TEXT("contact_released"), Releases);
		Out->SetArrayField(TEXT("exits"), Exits);
		return Out;
	}

	bool Ready(FAutomationTestBase& Test, const FRACImportedPackage& Package, std::initializer_list<const TCHAR*> Ids)
	{
		if (!Package.Problem.IsEmpty())
		{
			Test.AddError(Package.Problem);
			return false;
		}
		for (const TCHAR* Id : Ids)
		{
			UAnimSequence* const* Clip = Package.Clips.Find(Id);
			if (!Clip || !*Clip || !(*Clip)->GetAssetUserData<URACMotionClipData>())
			{
				Test.AddError(FString::Printf(TEXT("clip %s is not imported with its package data"), Id));
				return false;
			}
		}
		return true;
	}

	void Settle(FRACTestWorld& World, int32 Ticks)
	{
		for (int32 i = 0; i < Ticks; ++i)
		{
			World.Tick();
		}
	}

	FVector Flat(const FVector& V) { return FVector(V.X, V.Y, 0.0); }

	TSharedRef<FJsonObject> Header(const TCHAR* Test, int32 Hz, const FRACImportedPackage& Package)
	{
		TSharedRef<FJsonObject> Out = MakeShared<FJsonObject>();
		Out->SetStringField(TEXT("schema"), TEXT("reference-asset-compiler.ue-motion-trace.v1"));
		Out->SetStringField(TEXT("test"), Test);
		Out->SetNumberField(TEXT("tick_hz"), Hz);
		Out->SetStringField(TEXT("simulation"), TEXT("none: a UWorld game world ticked headless (-nullrhi) with CharacterMovementComponent and montage root motion"));
		TSharedRef<FJsonObject> Clips = MakeShared<FJsonObject>();
		for (const auto& Pair : Package.Revisions)
		{
			Clips->SetStringField(Pair.Key, FString::Printf(TEXT("r%d %s"), Pair.Value, *Package.Paths[Pair.Key]));
		}
		Out->SetObjectField(TEXT("clips"), Clips);
		return Out;
	}

	ARACMotionCharacter* Standing(FRACTestWorld& World, const FRACImportedPackage& Package)
	{
		check(World.IsReady());
		ARACMotionCharacter* Character = World.SpawnCharacter(Package.Mesh, FVector::ZeroVector);
		Character->Performer->SetLocomotion(Package.Clips[TEXT("idle-loop")]);
		Settle(World, World.TickHz / 4);
		return Character;
	}
}

// ---------------------------------------------------------------------------------------------

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FRACMotionFiringRuleTest, "RAC.Motion.FiringRule", Flags)

bool FRACMotionFiringRuleTest::RunTest(const FString&)
{
	// The same table as tests/test_motion_package.py: an exact-tick event fires on its tick.
	struct FCase { int64 N, D; int32 Hz; int64 Tick; };
	const FCase Cases[] = {
		{1, 5, 30, 6}, {1, 5, 60, 12}, {1, 5, 120, 24},
		{9, 10, 30, 27}, {9, 10, 60, 54}, {9, 10, 120, 108},
		{5, 8, 30, 19}, {5, 8, 60, 38}, {5, 8, 120, 75},
		{19, 20, 30, 29}, {19, 20, 60, 57}, {19, 20, 120, 114},
		{0, 1, 30, 0}, {1001, 30000, 30, 2}, {1, 30, 30, 1},
	};
	for (const FCase& Case : Cases)
	{
		TestEqual(FString::Printf(TEXT("%lld/%lld s at %d Hz"), Case.N, Case.D, Case.Hz),
			FRACMotionFiringRule::FireTick(Case.N, Case.D, Case.Hz, 0), Case.Tick);
		TestEqual(TEXT("a start tick shifts the event by the same amount"),
			FRACMotionFiringRule::FireTick(Case.N, Case.D, Case.Hz, 7), Case.Tick + 7);
	}
	return true;
}

// ---------------------------------------------------------------------------------------------

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FRACMotionLocomotionTest, "RAC.Motion.Locomotion", Flags)

bool FRACMotionLocomotionTest::RunTest(const FString&)
{
	const FRACImportedPackage Package = FRACImportedPackage::Load({});
	if (!Ready(*this, Package, {TEXT("walk-loop")}))
	{
		return false;
	}
	for (const int32 Hz : Rates)
	{
		FRACTestWorld World(Hz);
		ARACMotionCharacter* Character = World.SpawnCharacter(Package.Mesh, FVector::ZeroVector);
		UCharacterMovementComponent* Movement = Character->GetCharacterMovement();
		const float Speed = 150.f;
		Movement->MaxWalkSpeed = Speed;
		Movement->MaxAcceleration = 1.0e6f;
		Movement->BrakingDecelerationWalking = 1.0e6f;
		Character->Performer->SetLocomotion(Package.Clips[TEXT("walk-loop")]);
		Settle(World, Hz / 4);
		const FVector Start = Character->GetActorLocation();
		const int32 Ticks = Hz * 2;
		double WorstRootDrift = 0.0, WorstSpeedError = 0.0, WorstZ = 0.0;
		FVector Previous = Start;
		TArray<TSharedPtr<FJsonValue>> Samples;
		for (int32 i = 0; i < Ticks; ++i)
		{
			Character->AddMovementInput(FVector::ForwardVector, 1.f);
			World.Tick();
			const FVector Now = Character->GetActorLocation();
			const double Step = FVector::Dist2D(Now, Previous) * Hz;
			WorstSpeedError = FMath::Max(WorstSpeedError, FMath::Abs(Step - Speed));
			WorstRootDrift = FMath::Max(WorstRootDrift, Flat(BoneComponent(Character, Root)).Size());
			WorstZ = FMath::Max(WorstZ, FMath::Abs(Now.Z - Start.Z));
			Previous = Now;
			if (i % (Hz / 10) == 0)
			{
				TSharedRef<FJsonObject> Sample = MakeShared<FJsonObject>();
				Sample->SetNumberField(TEXT("tick"), Character->Performer->TickIndex - 1);
				Sample->SetField(TEXT("capsule"), VecValue(Now));
				Sample->SetField(TEXT("root_component"), VecValue(BoneComponent(Character, Root)));
				Sample->SetField(TEXT("hips_world"), VecValue(BoneWorld(Character, Hips)));
				Samples.Add(MakeShared<FJsonValueObject>(Sample));
			}
		}
		const double Travel = FVector::Dist2D(Character->GetActorLocation(), Start);
		const double Expected = Speed * Ticks / double(Hz);
		TestTrue(FString::Printf(TEXT("%d Hz: the in-place clip leaves its root at the capsule (worst %.4f cm)"), Hz, WorstRootDrift),
			WorstRootDrift <= 0.1);
		TestTrue(FString::Printf(TEXT("%d Hz: the controller owns travel: %.3f cm against %.3f cm"), Hz, Travel, Expected),
			FMath::Abs(Travel - Expected) <= 0.01 * Expected);
		TestTrue(FString::Printf(TEXT("%d Hz: the capsule stays on the floor (worst %.4f cm)"), Hz, WorstZ), WorstZ <= 1.0);
		TSharedRef<FJsonObject> Trace = Header(TEXT("RAC.Motion.Locomotion"), Hz, Package);
		Trace->SetNumberField(TEXT("commanded_speed_cm_s"), Speed);
		Trace->SetNumberField(TEXT("ticks"), Ticks);
		Trace->SetNumberField(TEXT("capsule_travel_cm"), Travel);
		Trace->SetNumberField(TEXT("expected_travel_cm"), Expected);
		Trace->SetNumberField(TEXT("worst_speed_error_cm_s"), WorstSpeedError);
		Trace->SetNumberField(TEXT("worst_root_drift_cm"), WorstRootDrift);
		Trace->SetNumberField(TEXT("worst_capsule_z_change_cm"), WorstZ);
		Trace->SetArrayField(TEXT("samples"), Samples);
		Write(FString::Printf(TEXT("locomotion-%d"), Hz), Trace);
	}
	return true;
}

// ---------------------------------------------------------------------------------------------

namespace
{
	struct FRootDrivenResult
	{
		double Travel = 0.0;
		FVector End = FVector::ZeroVector;
		double WorstRootOffset = 0.0;
		double WorstHipsJump = 0.0;
		double WorstHipsOffset = 0.0;
		TSharedPtr<FJsonObject> Playback;
		TArray<TSharedPtr<FJsonValue>> Samples;
		TArray<FString> Refusals;
		bool bWarped = false;
	};

	/** Plays one clip as an action and keeps ticking until it has exited and blended out. */
	FRootDrivenResult PlayAction(FRACTestWorld& World, ARACMotionCharacter* Character, UAnimSequence* Clip,
		float Blend, TOptional<FVector> WarpTarget, float MaxWarpCm)
	{
		FRootDrivenResult Result;
		URACMotionPerformer* Performer = Character->Performer;
		FNativeNotifies Native(Performer);
		const int32 Hz = World.TickHz;
		const FVector Start = Character->GetActorLocation();
		FRACMotionActionRequest Request;
		Request.Sequence = Clip;
		Request.BlendIn = Blend;
		Request.BlendOut = Blend;
		Request.WarpTarget = WarpTarget;
		Request.MaxWarpCm = MaxWarpCm;
		const int32 FirstFired = Performer->GetFired().Num(), FirstRelease = Performer->GetReleases().Num();
		const int32 FirstExit = Performer->GetExits().Num(), FirstRefusal = Performer->GetRefusals().Num();
		Performer->RequestAction(Request);
		FVector PreviousHips = BoneWorld(Character, Hips) - Character->GetActorLocation();
		int32 After = -1;
		for (int32 i = 0; i < Hz * 4 && After != 0; ++i)
		{
			World.Tick();
			const FVector Capsule = Character->GetActorLocation();
			const FVector HipsOffset = BoneWorld(Character, Hips) - Capsule;
			Result.WorstRootOffset = FMath::Max(Result.WorstRootOffset, Flat(BoneComponent(Character, Root)).Size());
			Result.WorstHipsJump = FMath::Max(Result.WorstHipsJump, Flat(HipsOffset - PreviousHips).Size());
			Result.WorstHipsOffset = FMath::Max(Result.WorstHipsOffset, Flat(HipsOffset).Size());
			PreviousHips = HipsOffset;
			const UAnimInstance* Instance = Character->GetMesh()->GetAnimInstance();
			const FAnimMontageInstance* Montage = Instance->MontageInstances.Num() ? Instance->MontageInstances.Last() : nullptr;
			TSharedRef<FJsonObject> Sample = MakeShared<FJsonObject>();
			Sample->SetNumberField(TEXT("tick"), Performer->TickIndex - 1);
			Sample->SetField(TEXT("capsule"), VecValue(Capsule));
			Sample->SetField(TEXT("root_world"), VecValue(BoneWorld(Character, Root)));
			Sample->SetField(TEXT("hips_world"), VecValue(BoneWorld(Character, Hips)));
			Sample->SetNumberField(TEXT("montage_position"), Montage ? Montage->GetPosition() : -1.0);
			Sample->SetNumberField(TEXT("montage_weight"), Montage ? Montage->GetWeight() : 0.0);
			Result.Samples.Add(MakeShared<FJsonValueObject>(Sample));
			if (After < 0 && Performer->GetExits().Num() > FirstExit)
			{
				After = FMath::CeilToInt(Blend * Hz) + 2;
			}
			else if (After > 0)
			{
				--After;
			}
		}
		Result.End = Character->GetActorLocation();
		Result.Travel = FVector::Dist2D(Result.End, Start);
		Result.Playback = Playback(Performer, Native, FirstFired, FirstRelease, FirstExit);
		for (int32 i = FirstRefusal; i < Performer->GetRefusals().Num(); ++i)
		{
			Result.Refusals.Add(Performer->GetRefusals()[i]);
		}
		Result.bWarped = Performer->WasWarpApplied();
		return Result;
	}

	FVector NaturalEndOf(const ARACMotionCharacter* Character, const UAnimSequence* Clip)
	{
		const FTransform Travel = UMotionWarpingUtilities::ExtractRootMotionFromAnimation(Clip, 0.f, Clip->GetPlayLength());
		const FVector World = Character->GetMesh()->GetComponentTransform().TransformVectorNoScale(Travel.GetLocation());
		return Character->GetActorLocation() + FVector(World.X, World.Y, 0.0);
	}
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FRACMotionRootDrivenTest, "RAC.Motion.RootDriven", Flags)

bool FRACMotionRootDrivenTest::RunTest(const FString&)
{
	const FRACImportedPackage Package = FRACImportedPackage::Load({});
	if (!Ready(*this, Package, {TEXT("roll-rm"), TEXT("idle-loop")}))
	{
		return false;
	}
	UAnimSequence* Roll = Package.Clips[TEXT("roll-rm")];
	const double Authored = Flat(Roll->GetAssetUserData<URACMotionClipData>()->RootTravelCm).Size();
	for (const int32 Hz : Rates)
	{
		for (const float Blend : {0.f, 0.15f})
		{
			FRACTestWorld World(Hz);
			ARACMotionCharacter* Character = Standing(World, Package);
			const FRootDrivenResult Result = PlayAction(World, Character, Roll, Blend, {}, 0.f);
			const FString Label = FString::Printf(TEXT("%d Hz, blend %.2f s"), Hz, Blend);
			TestTrue(Label + FString::Printf(TEXT(": the root bone never leaves the capsule (worst %.4f cm)"), Result.WorstRootOffset),
				Result.WorstRootOffset <= 0.1);
			TestTrue(Label + FString::Printf(TEXT(": the travel is handed over once, not doubled (%.3f of %.3f cm)"), Result.Travel, Authored),
				Result.Travel <= Authored + 1.0);
			if (Blend == 0.f)
			{
				TestTrue(Label + FString::Printf(TEXT(": the capsule travels the authored root travel (%.3f of %.3f cm)"), Result.Travel, Authored),
					FMath::Abs(Result.Travel - Authored) <= 1.0);
			}
			TSharedRef<FJsonObject> Trace = Header(TEXT("RAC.Motion.RootDriven"), Hz, Package);
			Trace->SetNumberField(TEXT("blend_s"), Blend);
			Trace->SetNumberField(TEXT("authored_travel_cm"), Authored);
			Trace->SetNumberField(TEXT("capsule_travel_cm"), Result.Travel);
			Trace->SetNumberField(TEXT("worst_root_offset_from_capsule_cm"), Result.WorstRootOffset);
			Trace->SetNumberField(TEXT("worst_hips_offset_from_capsule_cm"), Result.WorstHipsOffset);
			Trace->SetNumberField(TEXT("worst_hips_jump_per_tick_cm"), Result.WorstHipsJump);
			Trace->SetObjectField(TEXT("playback"), Result.Playback);
			Trace->SetArrayField(TEXT("samples"), Result.Samples);
			Write(FString::Printf(TEXT("root-driven-%d-blend%03d"), Hz, FMath::RoundToInt(Blend * 100)), Trace);
		}
	}
	return true;
}

// ---------------------------------------------------------------------------------------------

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FRACMotionWarpTest, "RAC.Motion.Warp", Flags)

bool FRACMotionWarpTest::RunTest(const FString&)
{
	const FRACImportedPackage Package = FRACImportedPackage::Load({});
	if (!Ready(*this, Package, {TEXT("roll-rm"), TEXT("idle-loop")}))
	{
		return false;
	}
	UAnimSequence* Roll = Package.Clips[TEXT("roll-rm")];
	const float Bound = 60.f;
	struct FCase { const TCHAR* Name; FVector Offset; bool bWithin; };
	// Short of and beside where the roll would end: 50 cm (inside the bound) and 150 cm (outside it).
	const FCase Cases[] = {{TEXT("inside"), FVector(-30.f, 40.f, 0.f), true}, {TEXT("outside"), FVector(-90.f, 120.f, 0.f), false}};
	for (const int32 Hz : Rates)
	{
		for (const FCase& Case : Cases)
		{
			FRACTestWorld World(Hz);
			ARACMotionCharacter* Character = Standing(World, Package);
			const FVector Natural = NaturalEndOf(Character, Roll);
			const FVector Target = Natural + Case.Offset;
			const FRootDrivenResult Result = PlayAction(World, Character, Roll, 0.f, Target, Bound);
			const double Miss = FVector::Dist2D(Result.End, Target);
			const double FromNatural = FVector::Dist2D(Result.End, Natural);
			const FString Label = FString::Printf(TEXT("%d Hz, %s"), Hz, Case.Name);
			if (Case.bWithin)
			{
				TestTrue(Label + TEXT(": the warp was applied"), Result.bWarped);
				TestTrue(Label + FString::Printf(TEXT(": the roll ends on the approach point (%.3f cm away)"), Miss), Miss <= 2.0);
			}
			else
			{
				TestFalse(Label + TEXT(": a target beyond the bound is not warped to"), Result.bWarped);
				TestEqual(Label + TEXT(": the refusal is reported"), Result.Refusals.Num(), 1);
				TestTrue(Label + FString::Printf(TEXT(": the roll ends where it was authored to (%.3f cm away)"), FromNatural), FromNatural <= 2.0);
			}
			TestTrue(Label + FString::Printf(TEXT(": the root bone stays at the capsule (worst %.4f cm)"), Result.WorstRootOffset),
				Result.WorstRootOffset <= 0.1);
			TSharedRef<FJsonObject> Trace = Header(TEXT("RAC.Motion.Warp"), Hz, Package);
			Trace->SetStringField(TEXT("case"), Case.Name);
			Trace->SetNumberField(TEXT("bound_cm"), Bound);
			Trace->SetField(TEXT("natural_end"), VecValue(Natural));
			Trace->SetField(TEXT("target"), VecValue(Target));
			Trace->SetNumberField(TEXT("target_from_natural_cm"), Flat(Case.Offset).Size());
			Trace->SetField(TEXT("capsule_end"), VecValue(Result.End));
			Trace->SetNumberField(TEXT("end_from_target_cm"), Miss);
			Trace->SetNumberField(TEXT("end_from_natural_cm"), FromNatural);
			Trace->SetBoolField(TEXT("warped"), Result.bWarped);
			TArray<TSharedPtr<FJsonValue>> Refusals;
			for (const FString& Refusal : Result.Refusals)
			{
				Refusals.Add(MakeShared<FJsonValueString>(Refusal));
			}
			Trace->SetArrayField(TEXT("refusals"), Refusals);
			Trace->SetNumberField(TEXT("worst_root_offset_from_capsule_cm"), Result.WorstRootOffset);
			Trace->SetObjectField(TEXT("playback"), Result.Playback);
			Write(FString::Printf(TEXT("warp-%d-%s"), Hz, Case.Name), Trace);
		}
	}
	return true;
}

// ---------------------------------------------------------------------------------------------

namespace
{
	struct FContactRun
	{
		TArray<FTransform> Hand;
		TArray<FVector> Upper;
		TArray<FVector> Lower;
		TArray<FVector> Anchor;
		TArray<float> Curve;
		TArray<float> Alpha;
		TArray<bool> Attached;
		TArray<bool> IK;
		TArray<FVector> PropFromHand;
		TSharedPtr<FJsonObject> Playback;
	};

	/** Plays the contact clip from a standstill; optionally cancels, or plays another montage over it, at a time. */
	FContactRun PlayContact(FRACTestWorld& World, ARACMotionCharacter* Character, UAnimSequence* Clip,
		const FVector& Displacement, USceneComponent* Prop, TOptional<double> StopAt, UAnimSequence* InterruptWith)
	{
		FContactRun Run;
		URACMotionPerformer* Performer = Character->Performer;
		const FRACMotionContact& Contact = Clip->GetAssetUserData<URACMotionClipData>()->Contacts[0];
		FNativeNotifies Native(Performer);
		FRACMotionActionRequest Request;
		Request.Sequence = Clip;
		Request.BlendIn = 0.f;
		Request.BlendOut = 0.2f;
		Request.AnchorDisplacement = Displacement;
		Request.Prop = Prop;
		const int32 FirstFired = Performer->GetFired().Num(), FirstRelease = Performer->GetReleases().Num();
		const int32 FirstExit = Performer->GetExits().Num();
		Performer->RequestAction(Request);
		const int64 Start = Performer->TickIndex;
		// The stop tick is the first at or after the requested time: Start + ceil(t * Hz).
		const int64 StopTick = StopAt.IsSet() ? Start + int64(FMath::CeilToDouble(StopAt.GetValue() * World.TickHz - 1e-9)) : -1;
		for (int32 i = 0; i < World.TickHz * 3; ++i)
		{
			if (Performer->TickIndex == StopTick)
			{
				if (InterruptWith)
				{
					Character->GetMesh()->GetAnimInstance()->PlaySlotAnimationAsDynamicMontage(InterruptWith, TEXT("DefaultSlot"), 0.1f, 0.1f);
				}
				else
				{
					Performer->RequestCancel();
				}
			}
			World.Tick();
			const URACMotionAnimInstance* Instance = Cast<URACMotionAnimInstance>(Character->GetMesh()->GetAnimInstance());
			const FTransform Hand = Character->GetMesh()->GetSocketTransform(Contact.Chain[2], RTS_World);
			Run.Hand.Add(Hand);
			Run.Upper.Add(BoneWorld(Character, Contact.Chain[0]));
			Run.Lower.Add(BoneWorld(Character, Contact.Chain[1]));
			Run.Anchor.Add(Character->GetMesh()->GetComponentTransform().TransformPosition(Contact.AnchorCm));
			Run.Curve.Add(Instance->GetLastCurveValue());
			Run.Alpha.Add(Instance->GetLastIKAlpha());
			Run.Attached.Add(Prop && Prop->GetAttachParent() == Character->GetMesh());
			Run.IK.Add(Performer->IsIKEnabled());
			Run.PropFromHand.Add(Prop ? Hand.InverseTransformPosition(Prop->GetComponentLocation()) : FVector::ZeroVector);
		}
		Run.Playback = Playback(Performer, Native, FirstFired, FirstRelease, FirstExit);
		return Run;
	}

	USceneComponent* SpawnProp(FRACTestWorld& World, const FVector& At)
	{
		AActor* Prop = World.Get()->SpawnActor<AActor>(AActor::StaticClass(), FTransform(At));
		USceneComponent* PropRoot = NewObject<USceneComponent>(Prop, TEXT("PropRoot"));
		PropRoot->SetMobility(EComponentMobility::Movable);
		Prop->SetRootComponent(PropRoot);
		PropRoot->RegisterComponent();
		PropRoot->SetWorldLocation(At);
		return PropRoot;
	}
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FRACMotionContactTest, "RAC.Motion.Contact", Flags)

bool FRACMotionContactTest::RunTest(const FString&)
{
	const FRACImportedPackage Package = FRACImportedPackage::Load({});
	if (!Ready(*this, Package, {TEXT("interact"), TEXT("idle-loop")}))
	{
		return false;
	}
	UAnimSequence* Interact = Package.Clips[TEXT("interact")];
	const URACMotionClipData* Data = Interact->GetAssetUserData<URACMotionClipData>();
	if (!TestEqual(TEXT("the interaction clip declares one contact"), Data->Contacts.Num(), 1))
	{
		return false;
	}
	const FRACMotionContact& Contact = Data->Contacts[0];
	// Where the real handle is, against where the clip was authored to meet it (world centimetres; the
	// character faces +X). One handle the arm can reach, one 4 cm further away than the clip reaches.
	struct FCase { const TCHAR* Name; FVector Displacement; };
	const FCase Cases[] = {{TEXT("reachable"), FVector(-4.f, 3.f, -2.f)}, {TEXT("beyond-reach"), FVector(4.f, -3.f, 2.f)}};
	for (const int32 Hz : Rates)
	{
		FContactRun Base;
		{
			FRACTestWorld World(Hz);
			Base = PlayContact(World, Standing(World, Package), Interact, FVector::ZeroVector, nullptr, {}, nullptr);
		}
		for (const FCase& Case : Cases)
		{
			const FVector Displacement = Case.Displacement;
			FContactRun Solved;
			{
				FRACTestWorld World(Hz);
				ARACMotionCharacter* Character = Standing(World, Package);
				const FVector Anchor = Character->GetMesh()->GetComponentTransform().TransformPosition(Contact.AnchorCm);
				Solved = PlayContact(World, Character, Interact, Displacement, SpawnProp(World, Anchor + Displacement), {}, nullptr);
			}
			// A two-bone solve without stretch reaches the target, or stops short by exactly how far it lies beyond the limb.
			double WorstHeld = 0.0, WorstBeyondReach = 0.0, WorstAgainstReach = 0.0, WorstLength = 0.0, WorstPalm = 0.0, WorstPropSlip = 0.0;
			int32 Held = 0, AttachedTicks = 0;
			TOptional<FVector> PropInHand;
			for (int32 i = 0; i < Solved.Hand.Num() && i < Base.Hand.Num(); ++i)
			{
				if (Base.Curve[i] >= 0.999f)
				{
					++Held;
					const FVector Target = Base.Hand[i].GetLocation() + Displacement;
					const double Limb = FVector::Dist(Base.Upper[i], Base.Lower[i]) + FVector::Dist(Base.Lower[i], Base.Hand[i].GetLocation());
					const double Beyond = FMath::Max(0.0, FVector::Dist(Target, Base.Upper[i]) - Limb);
					const double Error = FVector::Dist(Solved.Hand[i].GetLocation(), Target);
					WorstHeld = FMath::Max(WorstHeld, Error);
					WorstBeyondReach = FMath::Max(WorstBeyondReach, Beyond);
					WorstAgainstReach = FMath::Max(WorstAgainstReach, FMath::Abs(Error - Beyond));
					WorstLength = FMath::Max(WorstLength,
						FMath::Abs(FVector::Dist(Base.Hand[i].GetLocation(), Base.Anchor[i]) - Contact.EffectorOffsetCm.Size()));
					WorstPalm = FMath::Max(WorstPalm, FVector::Dist(Base.Hand[i].TransformPosition(Contact.EffectorOffsetCm), Base.Anchor[i]));
				}
				if (Solved.Attached[i])
				{
					++AttachedTicks;
					if (!PropInHand.IsSet())
					{
						PropInHand = Solved.PropFromHand[i];
					}
					WorstPropSlip = FMath::Max(WorstPropSlip, FVector::Dist(Solved.PropFromHand[i], PropInHand.GetValue()));
				}
			}
			const FString Label = FString::Printf(TEXT("%d Hz, %s"), Hz, Case.Name);
			TestTrue(Label + FString::Printf(TEXT(": the clip holds its contact for some ticks (%d)"), Held), Held > 0);
			TestTrue(Label + FString::Printf(TEXT(": the authored palm meets the authored anchor (worst %.4f cm)"), WorstPalm), WorstPalm <= 0.1);
			if (WorstBeyondReach == 0.0)
			{
				TestTrue(Label + FString::Printf(TEXT(": the hand IK takes the displaced contact (worst %.4f cm)"), WorstHeld), WorstHeld <= 0.1);
			}
			else
			{
				TestTrue(Label + FString::Printf(TEXT(": the hand stops short only by what lies beyond the limb (worst %.4f cm off)"), WorstAgainstReach),
					WorstAgainstReach <= 0.1);
			}
			TestTrue(Label + FString::Printf(TEXT(": the prop was attached for some ticks (%d)"), AttachedTicks), AttachedTicks > 0);
			TestTrue(Label + FString::Printf(TEXT(": the prop rides the hand while attached (worst slip %.4f cm)"), WorstPropSlip), WorstPropSlip <= 0.01);
			TestFalse(Label + TEXT(": the prop is released after the clip"), Solved.Attached.Last());
			TestFalse(Label + TEXT(": the IK is released after the clip"), Solved.IK.Last());

			TSharedRef<FJsonObject> Trace = Header(TEXT("RAC.Motion.Contact"), Hz, Package);
			Trace->SetStringField(TEXT("case"), Case.Name);
			Trace->SetField(TEXT("displacement_cm"), VecValue(Displacement));
			Trace->SetField(TEXT("authored_anchor_component_cm"), VecValue(Contact.AnchorCm));
			Trace->SetField(TEXT("effector_offset_cm"), VecValue(Contact.EffectorOffsetCm));
			Trace->SetStringField(TEXT("chain"), FString::Join(TArray<FString>{Contact.Chain[0].ToString(), Contact.Chain[1].ToString(), Contact.Chain[2].ToString()}, TEXT(" > ")));
			Trace->SetNumberField(TEXT("held_ticks"), Held);
			Trace->SetNumberField(TEXT("attached_ticks"), AttachedTicks);
			Trace->SetNumberField(TEXT("worst_held_error_cm"), WorstHeld);
			Trace->SetNumberField(TEXT("worst_target_beyond_limb_cm"), WorstBeyondReach);
			Trace->SetNumberField(TEXT("worst_error_against_reach_limit_cm"), WorstAgainstReach);
			Trace->SetNumberField(TEXT("worst_authored_hand_to_anchor_minus_offset_length_cm"), WorstLength);
			Trace->SetNumberField(TEXT("worst_palm_to_anchor_with_engine_bone_axes_cm"), WorstPalm);
			Trace->SetNumberField(TEXT("worst_prop_slip_cm"), WorstPropSlip);
			TArray<TSharedPtr<FJsonValue>> Curve, Alpha, Attached;
			for (int32 i = 0; i < Solved.Curve.Num(); ++i)
			{
				Curve.Add(MakeShared<FJsonValueNumber>(Solved.Curve[i]));
				Alpha.Add(MakeShared<FJsonValueNumber>(Solved.Alpha[i]));
				Attached.Add(MakeShared<FJsonValueBoolean>(Solved.Attached[i]));
			}
			Trace->SetArrayField(TEXT("curve_per_tick"), Curve);
			Trace->SetArrayField(TEXT("ik_alpha_per_tick"), Alpha);
			Trace->SetArrayField(TEXT("prop_attached_per_tick"), Attached);
			Trace->SetObjectField(TEXT("base_playback"), Base.Playback);
			Trace->SetObjectField(TEXT("playback"), Solved.Playback);
			Write(FString::Printf(TEXT("contact-%d-%s"), Hz, Case.Name), Trace);
		}
	}
	return true;
}

// ---------------------------------------------------------------------------------------------

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FRACMotionExitTest, "RAC.Motion.Exit", Flags)

bool FRACMotionExitTest::RunTest(const FString&)
{
	const FRACImportedPackage Package = FRACImportedPackage::Load({});
	if (!Ready(*this, Package, {TEXT("interact"), TEXT("idle-loop")}))
	{
		return false;
	}
	UAnimSequence* Interact = Package.Clips[TEXT("interact")];
	struct FCase { const TCHAR* Name; double At; bool bInterrupt; };
	// Before the grip (0.625 s), while it is held, after the release (1.375 s); on the very tick the knock
	// (0.875 s) is due, at every rate, where the cancellation must win; then another montage taking the slot.
	const FCase Cases[] = {
		{TEXT("cancel-before-grip"), 0.5, false}, {TEXT("cancel-during-contact"), 1.0, false},
		{TEXT("cancel-after-release"), 1.6, false}, {TEXT("cancel-on-knock-tick"), 0.875, false},
		{TEXT("interrupt-during-contact"), 1.0, true}};
	for (const int32 Hz : Rates)
	{
		for (const FCase& Case : Cases)
		{
			FRACTestWorld World(Hz);
			ARACMotionCharacter* Character = Standing(World, Package);
			USceneComponent* Prop = SpawnProp(World, Character->GetActorLocation() + FVector(50.f, 0.f, 40.f));
			const FContactRun Run = PlayContact(World, Character, Interact, FVector(4.f, -3.f, 2.f), Prop,
				Case.At, Case.bInterrupt ? Package.Clips[TEXT("idle-loop")] : nullptr);
			const TArray<TSharedPtr<FJsonValue>>& Exits = Run.Playback->GetArrayField(TEXT("exits"));
			const TArray<TSharedPtr<FJsonValue>>& Releases = Run.Playback->GetArrayField(TEXT("contact_released"));
			const FString Label = FString::Printf(TEXT("%d Hz, %s"), Hz, Case.Name);
			const FString Expected = Case.bInterrupt ? TEXT("interrupted") : TEXT("cancel");
			TestEqual(Label + TEXT(": one exit"), Exits.Num(), 1);
			if (Exits.Num() == 1)
			{
				TestEqual(Label + TEXT(": the exit is the ") + Expected, Exits[0]->AsObject()->GetStringField(TEXT("by")), Expected);
			}
			const int64 Stop = Exits.Num() ? int64(Exits[0]->AsObject()->GetNumberField(TEXT("tick"))) : -1;
			TSet<FString> FiredNames;
			for (const TSharedPtr<FJsonValue>& Fired : Run.Playback->GetArrayField(TEXT("fired")))
			{
				FiredNames.Add(Fired->AsObject()->GetStringField(TEXT("name")));
				TestTrue(Label + TEXT(": nothing fires on or after the exit tick"), int64(Fired->AsObject()->GetNumberField(TEXT("tick"))) < Stop);
			}
			const int64 Start = int64(Run.Playback->GetNumberField(TEXT("start_tick")));
			// An opened contact is released exactly once; one never opened is never released.
			TestEqual(Label + TEXT(": the contact is released once if it opened"), Releases.Num(), FiredNames.Contains(TEXT("grip")) ? 1 : 0);
			if (FCString::Strcmp(Case.Name, TEXT("cancel-on-knock-tick")) == 0)
			{
				TestEqual(Label + TEXT(": the cancellation lands on the knock's tick"),
					Stop, FRACMotionFiringRule::FireTick(7, 8, Hz, Start));
				TestTrue(Label + TEXT(": the grip fired and the knock did not"), FiredNames.Contains(TEXT("grip")) && !FiredNames.Contains(TEXT("knock")));
			}
			TestFalse(Label + TEXT(": the prop is released"), Run.Attached.Last());
			TestFalse(Label + TEXT(": the IK is released"), Run.IK.Last());
			// Released means no IK weight at all from the tick after the exit, even while the clip
			// blends out still carrying its contact curve.
			float WorstAlphaAfterExit = 0.f;
			for (int32 i = int32(Stop - Start) + 1; Stop >= 0 && i < Run.Alpha.Num(); ++i)
			{
				WorstAlphaAfterExit = FMath::Max(WorstAlphaAfterExit, Run.Alpha[i]);
			}
			TestEqual(Label + TEXT(": no IK weight after the exit"), WorstAlphaAfterExit, 0.f);
			// The clip blends out rather than popping: from its last pose before the exit, no single
			// tick moves the hand further than the blend's steepest slope allows (1.5 / blend ticks
			// for the engine's eased blend), plus a tenth of the way for the clips' own motion.
			const double BlendS = Case.bInterrupt ? 0.1 : 0.2;
			const double AllowedShare = FMath::Min(0.9, 1.5 / FMath::CeilToDouble(BlendS * Hz - 1e-9) + 0.1);
			const int32 ExitIndex = int32(Stop - Start);
			double FirstStep = 0.0, Gap = 0.0;
			if (ExitIndex >= 1 && ExitIndex < Run.Hand.Num())
			{
				for (int32 i = ExitIndex; i < Run.Hand.Num(); ++i)
				{
					FirstStep = FMath::Max(FirstStep, FVector::Dist(Run.Hand[i].GetLocation(), Run.Hand[i - 1].GetLocation()));
				}
				Gap = FVector::Dist(Run.Hand.Last().GetLocation(), Run.Hand[ExitIndex - 1].GetLocation());
				if (Gap > 5.0)
				{
					TestTrue(Label + FString::Printf(TEXT(": the clip blends out (worst step %.2f of %.2f cm, at most %.0f%%)"),
						FirstStep, Gap, 100.0 * AllowedShare), FirstStep <= AllowedShare * Gap);
				}
			}
			TSharedRef<FJsonObject> Trace = Header(TEXT("RAC.Motion.Exit"), Hz, Package);
			Trace->SetStringField(TEXT("case"), Case.Name);
			Trace->SetNumberField(TEXT("at_s"), Case.At);
			Trace->SetStringField(TEXT("by"), Expected);
			Trace->SetNumberField(TEXT("hand_worst_step_from_exit_cm"), FirstStep);
			Trace->SetNumberField(TEXT("hand_settle_distance_after_exit_cm"), Gap);
			Trace->SetNumberField(TEXT("allowed_step_share"), AllowedShare);
			TArray<TSharedPtr<FJsonValue>> Attached, IK;
			for (int32 i = 0; i < Run.Attached.Num(); ++i)
			{
				Attached.Add(MakeShared<FJsonValueBoolean>(Run.Attached[i]));
				IK.Add(MakeShared<FJsonValueBoolean>(Run.IK[i]));
			}
			Trace->SetArrayField(TEXT("prop_attached_per_tick"), Attached);
			Trace->SetArrayField(TEXT("ik_enabled_per_tick"), IK);
			Trace->SetObjectField(TEXT("playback"), Run.Playback);
			Write(FString::Printf(TEXT("exit-%d-%s"), Hz, Case.Name), Trace);
		}
	}
	return true;
}

// ---------------------------------------------------------------------------------------------

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FRACMotionRepeatTest, "RAC.Motion.Repeat", Flags)

bool FRACMotionRepeatTest::RunTest(const FString&)
{
	const FRACImportedPackage Package = FRACImportedPackage::Load({});
	if (!Ready(*this, Package, {TEXT("roll-rm"), TEXT("interact"), TEXT("idle-loop")}))
	{
		return false;
	}
	for (const int32 Hz : Rates)
	{
		FRACTestWorld World(Hz);
		ARACMotionCharacter* Character = Standing(World, Package);
		TArray<TSharedPtr<FJsonValue>> Plays;
		// Back to back: roll, roll, interact, roll. Each playback fires each of its events once.
		for (const TCHAR* Id : {TEXT("roll-rm"), TEXT("roll-rm"), TEXT("interact"), TEXT("roll-rm")})
		{
			UAnimSequence* Clip = Package.Clips[Id];
			const FRootDrivenResult Result = PlayAction(World, Character, Clip, 0.1f, {}, 0.f);
			const TSharedRef<FJsonObject> Play = Result.Playback.ToSharedRef();
			Play->SetStringField(TEXT("clip"), Id);
			TMap<FString, int32> Counts, EngineCounts;
			TMap<FString, int64> RuleTick, EngineTick;
			for (const TSharedPtr<FJsonValue>& Fired : Play->GetArrayField(TEXT("fired")))
			{
				Counts.FindOrAdd(Fired->AsObject()->GetStringField(TEXT("name")))++;
				RuleTick.Add(Fired->AsObject()->GetStringField(TEXT("name")), int64(Fired->AsObject()->GetNumberField(TEXT("tick"))));
			}
			// The engine's own notify dispatch, observed: each event once, never early, at most one
			// tick late (its float time can land just past a tick). The rule above is the authority.
			for (const TSharedPtr<FJsonValue>& Native : Play->GetArrayField(TEXT("engine_notifies")))
			{
				EngineCounts.FindOrAdd(Native->AsObject()->GetStringField(TEXT("name")))++;
				EngineTick.Add(Native->AsObject()->GetStringField(TEXT("name")), int64(Native->AsObject()->GetNumberField(TEXT("tick"))));
			}
			int32 Declared = 0;
			for (const FAnimNotifyEvent& Event : Clip->Notifies)
			{
				if (const URACMotionEventNotify* Notify = Cast<URACMotionEventNotify>(Event.Notify))
				{
					++Declared;
					TestEqual(FString::Printf(TEXT("%d Hz, %s: %s fires once"), Hz, Id, *Notify->EventName.ToString()),
						Counts.FindRef(Notify->EventName.ToString()), 1);
					const FString Name = Notify->EventName.ToString();
					TestEqual(FString::Printf(TEXT("%d Hz, %s: the engine dispatches %s once"), Hz, Id, *Name), EngineCounts.FindRef(Name), 1);
					const int64 Late = EngineTick.FindRef(Name) - RuleTick.FindRef(Name);
					TestTrue(FString::Printf(TEXT("%d Hz, %s: the engine's %s is %lld ticks from the rule"), Hz, Id, *Name, Late), Late >= 0 && Late <= 1);
				}
			}
			TestTrue(FString::Printf(TEXT("%d Hz, %s: the clip carries its events"), Hz, Id), Declared > 0);
			TestEqual(FString::Printf(TEXT("%d Hz, %s: nothing else fires"), Hz, Id), Play->GetArrayField(TEXT("fired")).Num(), Declared);
			Plays.Add(MakeShared<FJsonValueObject>(Play));
		}
		TSharedRef<FJsonObject> Trace = Header(TEXT("RAC.Motion.Repeat"), Hz, Package);
		Trace->SetArrayField(TEXT("playbacks"), Plays);
		Write(FString::Printf(TEXT("repeat-%d"), Hz), Trace);
	}
	return true;
}

// ---------------------------------------------------------------------------------------------

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FRACMotionCrossoverTest, "RAC.Motion.Crossover", Flags)

bool FRACMotionCrossoverTest::RunTest(const FString&)
{
	const FRACImportedPackage Package = FRACImportedPackage::Load({});
	if (!Ready(*this, Package, {TEXT("interact"), TEXT("idle-loop"), TEXT("walk-loop")}))
	{
		return false;
	}
	UAnimSequence* Interact = Package.Clips[TEXT("interact")];
	UAnimSequence* Idle = Package.Clips[TEXT("idle-loop")];
	const FName Hand = Interact->GetAssetUserData<URACMotionClipData>()->Contacts[0].Chain[2];
	// While montages hold the whole slot, the pose under them has no say. The interact clip, then
	// the idle taking the slot over 0.1 s, must pose the hand the same over a walk cycle as over
	// the reference pose, including every tick of the crossover.
	for (const int32 Hz : Rates)
	{
		TArray<FVector> Hands[2];
		for (int32 Base = 0; Base < 2; ++Base)
		{
			FRACTestWorld World(Hz);
			ARACMotionCharacter* Character = Standing(World, Package);
			Character->Performer->SetLocomotion(Base == 0 ? Package.Clips[TEXT("walk-loop")] : nullptr);
			UAnimInstance* Instance = Character->GetMesh()->GetAnimInstance();
			Instance->PlaySlotAnimationAsDynamicMontage(Interact, TEXT("DefaultSlot"), 0.f, 0.f);
			for (int32 i = 0; i < Hz; ++i)
			{
				if (i == Hz / 2)
				{
					Instance->PlaySlotAnimationAsDynamicMontage(Idle, TEXT("DefaultSlot"), 0.1f, 0.1f);
				}
				World.Tick();
				Hands[Base].Add(BoneWorld(Character, Hand) - Character->GetActorLocation());
			}
		}
		double Worst = 0.0;
		int32 WorstTick = -1;
		for (int32 i = 0; i < Hands[0].Num() && i < Hands[1].Num(); ++i)
		{
			const double Difference = FVector::Dist(Hands[0][i], Hands[1][i]);
			if (Difference > Worst)
			{
				Worst = Difference;
				WorstTick = i;
			}
		}
		TestTrue(FString::Printf(TEXT("%d Hz: the base pose has no say under a full slot (worst %.4f cm, tick %d)"), Hz, Worst, WorstTick),
			Worst <= 0.01);
		TSharedRef<FJsonObject> Trace = Header(TEXT("RAC.Motion.Crossover"), Hz, Package);
		Trace->SetNumberField(TEXT("crossover_starts_tick"), Hz / 2);
		Trace->SetNumberField(TEXT("worst_hand_difference_cm"), Worst);
		Trace->SetNumberField(TEXT("worst_tick"), WorstTick);
		Write(FString::Printf(TEXT("crossover-%d"), Hz), Trace);
	}
	return true;
}
