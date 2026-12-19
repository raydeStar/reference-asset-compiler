// SPDX-License-Identifier: MIT
//
// A cooked-game playtest of one motion-package clip. The director spawns the RACMotion
// character, holds the engine at a fixed frame rate, plays the clip through scripted
// scenarios on the performer and writes what happened, tick by tick. It judges nothing:
// scripts/ue5/motion_trace_check.py and scripts/ue5/motion_playtest.py check the traces,
// and a person judges how the motion looks.

#include "RACMotionPlaytestDirector.h"

#include "Animation/AnimMontage.h"
#include "Animation/AnimSequence.h"
#include "Camera/CameraActor.h"
#include "Camera/CameraComponent.h"
#include "Components/BoxComponent.h"
#include "Components/InputComponent.h"
#include "Components/SkeletalMeshComponent.h"
#include "Components/StaticMeshComponent.h"
#include "Dom/JsonObject.h"
#include "DynamicRHI.h"
#include "Engine/Engine.h"
#include "Engine/GameViewportClient.h"
#include "Engine/SkeletalMesh.h"
#include "Engine/StaticMesh.h"
#include "Engine/StaticMeshActor.h"
#include "Engine/World.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "GameFramework/PlayerController.h"
#include "HAL/FileManager.h"
#include "HAL/IConsoleManager.h"
#include "HAL/PlatformMisc.h"
#include "HAL/PlatformProperties.h"
#include "HAL/PlatformTime.h"
#include "InputCoreTypes.h"
#include "Kismet/GameplayStatics.h"
#include "Materials/MaterialInstanceDynamic.h"
#include "Materials/MaterialInterface.h"
#include "Misc/App.h"
#include "Misc/CommandLine.h"
#include "Misc/EngineVersion.h"
#include "Misc/FileHelper.h"
#include "Misc/Paths.h"
#include "Policies/CondensedJsonPrintPolicy.h"
#include "ProfilingDebugging/CsvProfiler.h"
#include "ProfilingDebugging/MiscTrace.h"
#include "RACMotionAnimInstance.h"
#include "RACMotionCharacter.h"
#include "RACMotionClipData.h"
#include "RACMotionEventNotify.h"
#include "RACMotionFiringRule.h"
#include "RACMotionPerformer.h"
#include "RenderTimer.h"
#include "RHIGlobals.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"
#include "UnrealClient.h"

#if PLATFORM_WINDOWS
#include "Windows/WindowsHWrapper.h"
#endif

using namespace RACMotionPlaytest;

namespace
{
	/**
	 * Windows 11 ignores a process's timer-resolution request while its window is covered or
	 * minimised, so the engine's sleep before each fixed-rate frame wakes on the coarse system tick
	 * (about 15.6 ms) and frames come late. The playtest window is often behind other work, so this
	 * process asks to keep its timer resolution and execution speed. Only this process is affected.
	 */
	FString KeepTimersPrecise()
	{
#if PLATFORM_WINDOWS
#ifndef PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION
#define PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION 0x4
#endif
		PROCESS_POWER_THROTTLING_STATE State = {};
		State.Version = PROCESS_POWER_THROTTLING_CURRENT_VERSION;
		State.ControlMask = PROCESS_POWER_THROTTLING_EXECUTION_SPEED | PROCESS_POWER_THROTTLING_IGNORE_TIMER_RESOLUTION;
		State.StateMask = 0;
		if (::SetProcessInformation(::GetCurrentProcess(), ProcessPowerThrottling, &State, sizeof(State)))
		{
			return TEXT("opted out: timer resolution and execution speed are kept while the window is covered");
		}
		return FString::Printf(TEXT("not opted out: SetProcessInformation failed with %u"), uint32(::GetLastError()));
#else
		return TEXT("not applicable: not Windows");
#endif
	}

	const TCHAR* TraceSchema = TEXT("reference-asset-compiler.ue-motion-trace.v1");
	const TCHAR* RunSchema = TEXT("reference-asset-compiler.ue-motion-playtest-run.v1");
	/** The capsule's half height plus the half centimetre the engine tests spawn above the floor. */
	constexpr double SpawnHeight = 88.0 + 0.5;
	constexpr float BlendOut = 0.2f;
	constexpr float InterruptBlend = 0.1f;
	constexpr uint64 StatusKey = 0x5241434D50000000ull;

	struct FFrac
	{
		int64 N = 0;
		int64 D = 1;
	};

	int64 Gcd(int64 A, int64 B)
	{
		A = A < 0 ? -A : A;
		B = B < 0 ? -B : B;
		while (B != 0)
		{
			const int64 R = A % B;
			A = B;
			B = R;
		}
		return A == 0 ? 1 : A;
	}

	FFrac Reduce(FFrac F)
	{
		const int64 G = Gcd(F.N, F.D);
		return {F.N / G, F.D / G};
	}

	FFrac Add(FFrac A, FFrac B) { return Reduce({A.N * B.D + B.N * A.D, A.D * B.D}); }
	FFrac Sub(FFrac A, FFrac B) { return Reduce({A.N * B.D - B.N * A.D, A.D * B.D}); }
	FFrac Half(FFrac A) { return Reduce({A.N, A.D * 2}); }
	bool Less(FFrac A, FFrac B) { return A.N * B.D < B.N * A.D; }
	double AsDouble(FFrac A) { return double(A.N) / double(A.D); }

	FString FracText(FFrac A)
	{
		const FFrac R = Reduce(A);
		return R.D == 1 ? FString::Printf(TEXT("%lld"), R.N) : FString::Printf(TEXT("%lld/%lld"), R.N, R.D);
	}

	TSharedRef<FJsonValue> Num(double Value)
	{
		return MakeShared<FJsonValueNumber>(Value);
	}

	TSharedRef<FJsonValue> Vec(const FVector& V)
	{
		return MakeShared<FJsonValueArray>(TArray<TSharedPtr<FJsonValue>>{Num(V.X), Num(V.Y), Num(V.Z)});
	}

	TSharedRef<FJsonObject> FractionObject(FFrac F)
	{
		const FFrac R = Reduce(F);
		TSharedRef<FJsonObject> Out = MakeShared<FJsonObject>();
		Out->SetNumberField(TEXT("numerator"), double(R.N));
		Out->SetNumberField(TEXT("denominator"), double(R.D));
		return Out;
	}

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

	int32 TicksFor(double Seconds, int32 Hz)
	{
		return FMath::Max(1, FMath::CeilToInt(Seconds * Hz - 1e-9));
	}

	FString CVarText(const TCHAR* Name)
	{
		IConsoleVariable* Variable = IConsoleManager::Get().FindConsoleVariable(Name);
		return Variable ? Variable->GetString() : FString();
	}
}

ARACMotionPlaytestGameMode::ARACMotionPlaytestGameMode(const FObjectInitializer& ObjectInitializer)
	: Super(ObjectInitializer)
{
	DefaultPawnClass = nullptr;
}

ARACMotionPlaytestDirector::ARACMotionPlaytestDirector(const FObjectInitializer& ObjectInitializer)
	: Super(ObjectInitializer)
{
	PrimaryActorTick.bCanEverTick = true;
	PrimaryActorTick.bStartWithTickEnabled = true;
	PrimaryActorTick.bTickEvenWhenPaused = true;
	// After the performer: on tick K the director samples what K did and arranges K + 1.
	PrimaryActorTick.TickGroup = TG_PostUpdateWork;
	RootComponent = CreateDefaultSubobject<USceneComponent>(TEXT("Root"));
}

void ARACMotionPlaytestDirector::BeginPlay()
{
	Super::BeginPlay();
	if (!Setup())
	{
		Fail(Problems.Num() ? Problems.Last() : FString(TEXT("setup failed")), 2);
	}
}

void ARACMotionPlaytestDirector::EndPlay(const EEndPlayReason::Type Reason)
{
	URACMotionEventNotify::Observer() = nullptr;
	Super::EndPlay(Reason);
}

bool ARACMotionPlaytestDirector::Setup()
{
	const TCHAR* Line = FCommandLine::Get();
	FParse::Value(Line, TEXT("RACPlaytestHz="), Hz);
	if (Hz < 15 || Hz > 240)
	{
		Problems.Add(FString::Printf(TEXT("-RACPlaytestHz=%d is outside 15..240"), Hz));
		return false;
	}
	FParse::Value(Line, TEXT("RACPlaytestOut="), OutDir);
	bQuitAfterPass = FParse::Param(Line, TEXT("RACPlaytestQuit"));
	bInteractive = !bQuitAfterPass;
	FParse::Value(Line, TEXT("RACPlaytestCamera="), CameraIndex);

	// A true fixed tick: every frame advances game time by exactly 1 / Hz, and the engine
	// waits so the frames come at that rate in real time (UEngine::UpdateTimeAndHandleMaxTickRate).
	if (GEngine)
	{
		GEngine->bUseFixedFrameRate = true;
		GEngine->FixedFrameRate = float(Hz);
	}
	PowerThrottling = KeepTimersPrecise();
	for (const TCHAR* Name : {TEXT("r.VSync"), TEXT("t.MaxFPS")})
	{
		if (IConsoleVariable* Variable = IConsoleManager::Get().FindConsoleVariable(Name))
		{
			Variable->Set(TEXT("0"), ECVF_SetByCode);
		}
	}

	if (!PickClip())
	{
		return false;
	}
	SpawnStage();
	BuildScenarios();
	FString Only;
	if (FParse::Value(Line, TEXT("RACPlaytestScenarios="), Only) && !Only.IsEmpty())
	{
		TArray<FString> Names;
		Only.ParseIntoArray(Names, TEXT(","));
		Scenarios.RemoveAll([&Names](const FScenario& S) { return !Names.Contains(S.Name); });
		if (Scenarios.Num() == 0)
		{
			Problems.Add(FString::Printf(TEXT("no scenario matches -RACPlaytestScenarios=%s"), *Only));
			return false;
		}
	}
	if (!OutDir.IsEmpty())
	{
		OutDir = FPaths::ConvertRelativePathToFull(OutDir);
		IFileManager::Get().MakeDirectory(*FPaths::Combine(OutDir, TEXT("traces")), true);
	}

	TWeakObjectPtr<ARACMotionPlaytestDirector> Weak(this);
	URACMotionEventNotify::Observer() = [Weak](const URACMotionEventNotify& Notify, USkeletalMeshComponent* Mesh)
	{
		ARACMotionPlaytestDirector* Self = Weak.Get();
		if (Self && Self->bRecording && Self->Character && Mesh == Self->Character->GetMesh())
		{
			Self->NativeNotifies.Add({Notify.EventName, Self->Character->Performer->TickIndex});
		}
	};

	if (APlayerController* Controller = GetWorld()->GetFirstPlayerController())
	{
		// Leave the mouse to the desktop; a person watches, nobody steers.
		Controller->SetShowMouseCursor(true);
		Controller->SetInputMode(FInputModeGameAndUI().SetHideCursorDuringCapture(false).SetLockMouseToViewportBehavior(EMouseLockMode::DoNotLock));
		if (bInteractive)
		{
			EnableInput(Controller);
			if (InputComponent)
			{
				InputComponent->BindKey(EKeys::C, IE_Pressed, this, &ARACMotionPlaytestDirector::NextCamera).bExecuteWhenPaused = true;
				InputComponent->BindKey(EKeys::SpaceBar, IE_Pressed, this, &ARACMotionPlaytestDirector::TogglePause).bExecuteWhenPaused = true;
				InputComponent->BindKey(EKeys::Escape, IE_Pressed, this, &ARACMotionPlaytestDirector::QuitByKey).bExecuteWhenPaused = true;
			}
		}
	}
	ViewThroughCamera();
	Phase = EPhase::Warmup;
	// Let the first frames' loading and pipeline creation pass before anything is measured.
	Countdown = TicksFor(1.5, Hz);
	UE_LOG(LogTemp, Display, TEXT("RAC_PLAYTEST_READY hz=%d clip=%s r%d package=%s scenarios=%d power_throttling=%s"), Hz, *ClipId,
		ClipRevision, *PackageId, Scenarios.Num(), *PowerThrottling);
	return true;
}

bool ARACMotionPlaytestDirector::PickClip()
{
	const TCHAR* Line = FCommandLine::Get();
	FString WantId;
	int32 WantRevision = 0;
	FParse::Value(Line, TEXT("RACPlaytestClip="), WantId);
	FParse::Value(Line, TEXT("RACPlaytestRevision="), WantRevision);
	if (!Rig)
	{
		Problems.Add(TEXT("the map names no rig: rebuild it with scripts/ue5/motion_playtest_map.py"));
		return false;
	}
	UAnimSequence* Best = nullptr;
	int32 BestScore = -1;
	for (UAnimSequence* Candidate : Clips)
	{
		const URACMotionClipData* Data = Candidate ? Candidate->GetAssetUserData<URACMotionClipData>() : nullptr;
		if (!Data || Data->FpsNumerator <= 0 || Data->FpsDenominator <= 0 || Data->Frames < 2)
		{
			continue;
		}
		if ((!WantId.IsEmpty() && Data->ClipId != WantId) || (WantRevision > 0 && Data->Revision != WantRevision))
		{
			continue;
		}
		// Without a request, the newest revision of a clip with a contact: it exercises the most.
		const int32 Score = (Data->Contacts.Num() > 0 ? 1000000 : 0) + Data->Revision;
		if (Score > BestScore)
		{
			Best = Candidate;
			BestScore = Score;
		}
	}
	if (!Best)
	{
		Problems.Add(FString::Printf(TEXT("no imported clip with package data matches clip '%s' revision %d"), *WantId, WantRevision));
		return false;
	}
	Clip = Best;
	const URACMotionClipData* Data = Clip->GetAssetUserData<URACMotionClipData>();
	ClipId = Data->ClipId;
	ClipRevision = Data->Revision;
	PackageId = Data->PackageId;
	ContentSha256 = Data->ContentSha256;
	RootMotion = Data->RootMotion == ERACRootMotionPolicy::RootDriven ? TEXT("root_driven") : TEXT("in_place");
	DurationNumerator = int64(Data->Frames - 1) * Data->FpsDenominator;
	DurationDenominator = Data->FpsNumerator;
	if (Data->Contacts.Num() > 0 && Data->Contacts[0].Chain.Num() == 3)
	{
		EffectorBone = Data->Contacts[0].Chain[2];
		OpensEvent = Data->Contacts[0].OpensEvent;
		ClosesEvent = Data->Contacts[0].ClosesEvent;
	}
	return true;
}

void ARACMotionPlaytestDirector::BuildScenarios()
{
	Scenarios.Reset();
	const FFrac Duration = Reduce({DurationNumerator, DurationDenominator});
	const TArray<FRACScheduledEvent> Events = FRACMotionFiringRule::Schedule(Clip.Get(), Hz, 0);
	auto TimeOf = [&Events](FName Name, FFrac& Out)
	{
		for (const FRACScheduledEvent& Event : Events)
		{
			if (Event.Name == Name)
			{
				Out = Reduce({Event.TimeNumerator, Event.TimeDenominator});
				return true;
			}
		}
		return false;
	};

	FScenario Performance;
	Performance.Name = TEXT("performance");
	Performance.Test = TEXT("RAC.Playtest.Performance");
	Performance.Look = TEXT("The clip as authored, start to end. Watch the hand meet the knob, hold, and let go; feet planted; no pops.");
	Performance.TailSeconds = 0.4;
	Scenarios.Add(Performance);

	FScenario Move;
	Move.Name = TEXT("move");
	Move.Test = TEXT("RAC.Playtest.Move");
	Move.Look = TEXT("The controller pushes the capsule back at 40 cm/s while the in-place clip plays: the body travels with the capsule and the feet slide. A mechanics check, not a performance.");
	Move.MoveSpeedCmS = 40.0;
	Move.MoveDirection = FVector(-1.0, 0.0, 0.0);
	Move.TailSeconds = 0.4;
	Scenarios.Add(Move);

	FScenario Warp;
	Warp.Name = TEXT("warp");
	Warp.Test = TEXT("RAC.Playtest.Warp");
	Warp.Look = RootMotion == TEXT("in_place")
		? TEXT("A warp target 50 cm away is requested. An in-place clip has no root travel to warp: the performer refuses it and the clip plays where it stands.")
		: TEXT("A warp target 50 cm from where the clip ends is requested: the clip should land on it without a slide or a pop.");
	Warp.bWarp = true;
	Warp.WarpOffset = FVector(30.0, 40.0, 0.0);
	Warp.MaxWarpCm = 60.0;
	Warp.TailSeconds = 0.4;
	Scenarios.Add(Warp);

	auto AddStop = [this](const TCHAR* Name, EStop Stop, FFrac At, const FString& Look)
	{
		FScenario S;
		S.Name = Name;
		S.Test = TEXT("RAC.Playtest.Exit");
		S.Stop = Stop;
		S.StopNumerator = At.N;
		S.StopDenominator = At.D;
		S.Look = Look;
		S.TailSeconds = Stop == EStop::Interrupt ? 0.6 : BlendOut + 2.0 / Hz;
		Scenarios.Add(S);
	};

	FFrac Open, Close;
	if (!OpensEvent.IsNone() && TimeOf(OpensEvent, Open) && TimeOf(ClosesEvent, Close) && Less(Open, Close))
	{
		const FFrac Quarter{1, 4};
		const FFrac Before = Less(Quarter, Open) ? Sub(Open, Quarter) : Half(Open);
		const FFrac During = Half(Add(Open, Close));
		const FFrac After = Half(Add(Close, Duration));
		AddStop(TEXT("cancel-before-grip"), EStop::Cancel, Before,
			FString::Printf(TEXT("Cancelled at %s s, before '%s': the knob is never taken; the body eases out over %.1f s."), *FracText(Before),
				*OpensEvent.ToString(), BlendOut));
		AddStop(TEXT("cancel-during-contact"), EStop::Cancel, During,
			FString::Printf(TEXT("Cancelled at %s s while the knob is held: the hand lets go on that tick and the body eases out."), *FracText(During)));
		for (const FRACScheduledEvent& Event : Events)
		{
			const FFrac At = Reduce({Event.TimeNumerator, Event.TimeDenominator});
			if (Event.Name != OpensEvent && Event.Name != ClosesEvent && Less(Open, At) && Less(At, Close))
			{
				const FString Name = FString::Printf(TEXT("cancel-on-%s-tick"), *Event.Name.ToString());
				AddStop(*Name, EStop::Cancel, At,
					FString::Printf(TEXT("Cancelled at exactly %s s, the tick '%s' is due on: the cancel wins, so '%s' never fires."), *FracText(At),
						*Event.Name.ToString(), *Event.Name.ToString()));
				break;
			}
		}
		AddStop(TEXT("cancel-after-release"), EStop::Cancel, After,
			FString::Printf(TEXT("Cancelled at %s s, after '%s': the knob was already let go; the body eases out early."), *FracText(After),
				*ClosesEvent.ToString()));
		AddStop(TEXT("interrupt-during-contact"), EStop::Interrupt, During,
			FString::Printf(TEXT("At %s s another montage (the clip again, from its start) takes the slot: the hand lets go on that tick and the new motion blends in over %.1f s."),
				*FracText(During), InterruptBlend));
	}
	else
	{
		AddStop(TEXT("cancel-early"), EStop::Cancel, Reduce({Duration.N, Duration.D * 4}), TEXT("Cancelled a quarter of the way in: the body eases out."));
		AddStop(TEXT("cancel-midway"), EStop::Cancel, Half(Duration), TEXT("Cancelled halfway: the body eases out."));
		AddStop(TEXT("interrupt-midway"), EStop::Interrupt, Half(Duration), TEXT("Halfway, another montage takes the slot and blends in."));
	}
}

FVector ARACMotionPlaytestDirector::AnchorWorld() const
{
	const URACMotionClipData* Data = Clip ? Clip->GetAssetUserData<URACMotionClipData>() : nullptr;
	if (!Character || !Data || Data->Contacts.Num() == 0)
	{
		return GetActorLocation();
	}
	return Character->GetMesh()->GetComponentTransform().TransformPosition(Data->Contacts[0].AnchorCm);
}

void ARACMotionPlaytestDirector::SpawnStage()
{
	UWorld* World = GetWorld();
	StartFeet = GetActorLocation();

	// The engine tests' floor: a blocking box whose top is at the feet. The map's plane is only for the eye.
	Floor = World->SpawnActor<AActor>(AActor::StaticClass(), FTransform(StartFeet));
	UBoxComponent* Box = NewObject<UBoxComponent>(Floor, TEXT("Floor"));
	Box->SetBoxExtent(FVector(20000.0, 20000.0, 50.0));
	Box->SetCollisionProfileName(TEXT("BlockAll"));
	Box->SetHiddenInGame(true);
	Floor->SetRootComponent(Box);
	Box->RegisterComponent();
	Box->SetWorldLocation(StartFeet - FVector(0.0, 0.0, 50.0));

	FActorSpawnParameters Parameters;
	Parameters.SpawnCollisionHandlingOverride = ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
	Character = World->SpawnActor<ARACMotionCharacter>(StartFeet + FVector(0.0, 0.0, SpawnHeight), FRotator::ZeroRotator, Parameters);
	Character->UseMesh(Rig);
	Character->Performer->TickHz = Hz;
	// No idle in the package: the clip's first frame, held, is the stance between scenarios.
	Character->Performer->SetLocomotion(Clip);
	UCharacterMovementComponent* Movement = Character->GetCharacterMovement();
	Movement->MaxAcceleration = 1.0e6f;
	Movement->BrakingDecelerationWalking = 1.0e6f;
	RootBone = Character->GetMesh()->GetBoneName(0);
	PrimaryActorTick.AddPrerequisite(Character->Performer, Character->Performer->PrimaryComponentTick);

	auto Marker = [this, World](UStaticMesh* Mesh, const FVector& At, const FRotator& Rotation, const FVector& Scale, const FLinearColor& Color,
		UMaterialInstanceDynamic** OutMaterial) -> AStaticMeshActor*
	{
		if (!Mesh)
		{
			return nullptr;
		}
		AStaticMeshActor* Actor = World->SpawnActor<AStaticMeshActor>(At, Rotation);
		Actor->SetMobility(EComponentMobility::Movable);
		UStaticMeshComponent* Component = Actor->GetStaticMeshComponent();
		Component->SetStaticMesh(Mesh);
		Component->SetCollisionEnabled(ECollisionEnabled::NoCollision);
		Actor->SetActorScale3D(Scale);
		if (MarkerMaterial)
		{
			UMaterialInstanceDynamic* Material = UMaterialInstanceDynamic::Create(MarkerMaterial, Actor);
			Material->SetVectorParameterValue(TEXT("Color"), Color);
			Component->SetMaterial(0, Material);
			if (OutMaterial)
			{
				*OutMaterial = Material;
			}
		}
		return Actor;
	};

	if (!EffectorBone.IsNone())
	{
		UMaterialInstanceDynamic* Material = nullptr;
		// The anchor the contact meets, 5 cm across; it is the prop the performer attaches on the open and releases on every exit.
		Knob = Marker(KnobMesh, AnchorWorld(), FRotator::ZeroRotator, FVector(0.05), FLinearColor(0.9f, 0.55f, 0.1f), &Material);
		KnobMaterial = Material;
		if (!AnchorSurfaceNormal.IsNearlyZero())
		{
			// A stand-in door on the plane through the anchor, facing along the receipt's surface normal: context, not collision.
			const FVector Normal = Character->GetMesh()->GetComponentTransform().TransformVectorNoScale(AnchorSurfaceNormal.GetSafeNormal());
			const FVector Anchor = AnchorWorld();
			FVector Center = Anchor - Normal * 2.0;
			Center.Z = StartFeet.Z + 105.0;
			Door = Marker(BlockMesh, Center, FRotationMatrix::MakeFromXZ(Normal, FVector::UpVector).Rotator(), FVector(0.04, 0.9, 2.1),
				FLinearColor(0.35f, 0.3f, 0.27f), nullptr);
		}
	}

	struct FShot { FVector Eye; FVector Look; float Fov; };
	const FShot Shots[] = {
		{FVector(-150.0, -230.0, 165.0), FVector(35.0, -10.0, 110.0), 50.f},
		{FVector(40.0, -330.0, 125.0), FVector(35.0, 0.0, 105.0), 45.f}};
	for (const FShot& Shot : Shots)
	{
		const FVector Eye = StartFeet + Shot.Eye;
		ACameraActor* Camera = World->SpawnActor<ACameraActor>(Eye, (StartFeet + Shot.Look - Eye).Rotation());
		Camera->GetCameraComponent()->SetFieldOfView(Shot.Fov);
		Camera->GetCameraComponent()->SetConstraintAspectRatio(false);
		Cameras.Add(Camera);
	}
	CameraIndex = FMath::Clamp(CameraIndex, 0, Cameras.Num() - 1);
}

void ARACMotionPlaytestDirector::ViewThroughCamera()
{
	APlayerController* Controller = GetWorld()->GetFirstPlayerController();
	if (!Controller || !Cameras.IsValidIndex(CameraIndex))
	{
		return;
	}
	Controller->bAutoManageActiveCameraTarget = false;
	if (Controller->GetViewTarget() != Cameras[CameraIndex].Get())
	{
		Controller->SetViewTarget(Cameras[CameraIndex]);
	}
}

void ARACMotionPlaytestDirector::HoldStance()
{
	if (!Character)
	{
		return;
	}
	if (URACMotionAnimInstance* Instance = Cast<URACMotionAnimInstance>(Character->GetMesh()->GetAnimInstance()))
	{
		if (Instance->Locomotion == Clip)
		{
			Instance->LocomotionTime = 0.f;
		}
	}
}

void ARACMotionPlaytestDirector::ResetForScenario()
{
	const FScenario& S = Scenarios[ScenarioIndex];
	if (UAnimInstance* Instance = Character->GetMesh()->GetAnimInstance())
	{
		Instance->Montage_Stop(BlendOut, nullptr);
	}
	Character->SetActorLocationAndRotation(StartFeet + FVector(0.0, 0.0, SpawnHeight), FRotator::ZeroRotator, false, nullptr,
		ETeleportType::TeleportPhysics);
	UCharacterMovementComponent* Movement = Character->GetCharacterMovement();
	Movement->StopMovementImmediately();
	Movement->MaxWalkSpeed = S.MoveSpeedCmS > 0.0 ? float(S.MoveSpeedCmS) : 600.f;
	if (Knob)
	{
		Knob->DetachFromActor(FDetachmentTransformRules::KeepWorldTransform);
	}
	Phase = EPhase::Settle;
	Countdown = TicksFor(0.35, Hz);
}

void ARACMotionPlaytestDirector::StartScenario()
{
	const FScenario& S = Scenarios[ScenarioIndex];
	URACMotionPerformer* Performer = Character->Performer;
	Frames.Reset();
	NativeNotifies.Reset();
	bRecording = true;
	bStopIssued = false;
	ExitTick = -1;
	MoveInputTicks = 0;
	bInputGiven = false;
	FirstFired = Performer->GetFired().Num();
	FirstRelease = Performer->GetReleases().Num();
	FirstExit = Performer->GetExits().Num();
	FirstRefusal = Performer->GetRefusals().Num();
	if (Knob)
	{
		// Where the clip was authored to meet it, now that the capsule has settled on the floor.
		Knob->SetActorLocationAndRotation(AnchorWorld(), FRotator::ZeroRotator);
	}
	// The action starts on the performer's next tick.
	RequestTick = Performer->TickIndex;
	Record();

	FRACMotionActionRequest Request;
	Request.Sequence = Clip;
	Request.BlendIn = 0.f;
	Request.BlendOut = BlendOut;
	Request.Prop = Knob ? Knob->GetRootComponent() : nullptr;
	if (S.bWarp)
	{
		WarpTarget = Character->GetActorLocation() + S.WarpOffset;
		Request.WarpTarget = WarpTarget;
		Request.MaxWarpCm = float(S.MaxWarpCm);
	}
	StopTick = S.Stop != EStop::None ? FRACMotionFiringRule::FireTick(S.StopNumerator, S.StopDenominator, Hz, RequestTick) : -1;
	Performer->RequestAction(Request);
	if (S.MoveSpeedCmS > 0.0)
	{
		Character->AddMovementInput(S.MoveDirection, 1.f);
		++MoveInputTicks;
		bInputGiven = true;
	}
	TRACE_BOOKMARK(TEXT("RAC playtest %s start"), *S.Name);
	CSV_EVENT_GLOBAL(TEXT("RAC %s start"), *S.Name);
	UE_LOG(LogTemp, Display, TEXT("RAC_PLAYTEST_SCENARIO %s request_tick=%lld stop_tick=%lld"), *S.Name, RequestTick, StopTick);
	Phase = EPhase::Playing;
}

void ARACMotionPlaytestDirector::Record()
{
	FTickSample& F = Frames.AddDefaulted_GetRef();
	const URACMotionPerformer* Performer = Character->Performer;
	USkeletalMeshComponent* Mesh = Character->GetMesh();
	F.Tick = Performer->TickIndex - 1;
	F.GameTime = GetWorld()->GetTimeSeconds();
	F.GameDelta = GetWorld()->GetDeltaSeconds();
	F.AppDelta = FApp::GetDeltaTime();
	F.WallMs = LastWallMs;
	F.GameThreadMs = FPlatformTime::ToMilliseconds(GGameThreadTime);
	F.RenderThreadMs = FPlatformTime::ToMilliseconds(GRenderThreadTime);
	F.RHIThreadMs = FPlatformTime::ToMilliseconds(GRHIThreadTime);
	F.GPUMs = FPlatformTime::ToMilliseconds(RHIGetGPUFrameCycles(0));
	F.Capsule = Character->GetActorLocation();
	F.RootComponent = Mesh->GetSocketTransform(RootBone, RTS_Component).GetLocation();
	F.Hand = EffectorBone.IsNone() ? FVector::ZeroVector : Mesh->GetSocketTransform(EffectorBone, RTS_World).GetLocation();
	F.Knob = Knob ? Knob->GetActorLocation() : FVector::ZeroVector;
	F.bActive = Performer->IsActionActive();
	F.bContactOpen = Performer->IsContactOpen();
	F.bPropAttached = Performer->IsPropAttached();
	F.bIK = Performer->IsIKEnabled();
	F.bMoveInput = bInputGiven;
	bInputGiven = false;
	if (const URACMotionAnimInstance* Instance = Cast<URACMotionAnimInstance>(Mesh->GetAnimInstance()))
	{
		F.IKAlpha = Instance->GetLastIKAlpha();
		F.Curve = Instance->GetLastCurveValue();
		const FAnimMontageInstance* Montage = Instance->MontageInstances.Num() ? Instance->MontageInstances.Last() : nullptr;
		F.MontagePosition = Montage ? Montage->GetPosition() : -1.f;
		F.MontageWeight = Montage ? Montage->GetWeight() : 0.f;
	}
	if (KnobMaterial)
	{
		KnobMaterial->SetVectorParameterValue(TEXT("Color"), F.bPropAttached ? FLinearColor(0.1f, 0.8f, 0.2f) : FLinearColor(0.9f, 0.55f, 0.1f));
	}
}

void ARACMotionPlaytestDirector::Tick(float DeltaSeconds)
{
	Super::Tick(DeltaSeconds);
	const double Now = FPlatformTime::Seconds();
	LastWallMs = LastWall > 0.0 ? (Now - LastWall) * 1000.0 : 0.0;
	LastWall = Now;
	if (bQuitRequested || Phase == EPhase::Done || Phase == EPhase::Setup)
	{
		ShowStatus();
		return;
	}
	if (GetWorld()->IsPaused())
	{
		ShowStatus();
		return;
	}
	ViewThroughCamera();
	HoldStance();
	URACMotionPerformer* Performer = Character->Performer;
	switch (Phase)
	{
	case EPhase::Warmup:
		if (--Countdown <= 0)
		{
#if CSV_PROFILER
			if (!OutDir.IsEmpty() && Pass == 0 && FCsvProfiler::Get())
			{
				FCsvProfiler::Get()->BeginCapture(-1, OutDir, FString::Printf(TEXT("frames-%dhz.csv"), Hz));
				bCsvStarted = true;
			}
#endif
			ScenarioIndex = 0;
			Phase = EPhase::Reset;
		}
		break;
	case EPhase::Reset:
		ResetForScenario();
		break;
	case EPhase::Settle:
		if (--Countdown <= 0)
		{
			StartScenario();
		}
		break;
	case EPhase::Playing:
	{
		const FScenario& S = Scenarios[ScenarioIndex];
		Record();
		if (Performer->GetExits().Num() > FirstExit)
		{
			ExitTick = Performer->GetExits()[FirstExit].Tick;
			Phase = EPhase::Tail;
			Countdown = TicksFor(S.TailSeconds, Hz);
			break;
		}
		if (!Performer->IsActionActive() && Performer->TickIndex > RequestTick + 1)
		{
			FString Refusals = FString::Join(Performer->GetRefusals(), TEXT("; "));
			FinishScenario(FString::Printf(TEXT("the performer did not start the action: %s"), *Refusals));
			break;
		}
		const int64 Limit = int64(AsDouble({DurationNumerator, DurationDenominator}) * Hz) + 3 * Hz;
		if (Frames.Num() > Limit)
		{
			FinishScenario(TEXT("the action did not exit within its length plus 3 s"));
			break;
		}
		// Performer->TickIndex is the tick that runs next: arrange it.
		if (S.Stop != EStop::None && !bStopIssued && Performer->TickIndex == StopTick)
		{
			bStopIssued = true;
			if (S.Stop == EStop::Cancel)
			{
				Performer->RequestCancel();
			}
			else if (UAnimInstance* Instance = Character->GetMesh()->GetAnimInstance())
			{
				Instance->PlaySlotAnimationAsDynamicMontage(Clip, TEXT("DefaultSlot"), InterruptBlend, InterruptBlend);
			}
		}
		if (S.MoveSpeedCmS > 0.0)
		{
			Character->AddMovementInput(S.MoveDirection, 1.f);
			++MoveInputTicks;
			bInputGiven = true;
		}
		break;
	}
	case EPhase::Tail:
		Record();
		if (--Countdown <= 0)
		{
			FinishScenario(FString());
		}
		break;
	case EPhase::Finishing:
	{
		const bool bCsvDone = !CsvWritten.IsValid() || CsvWritten.IsReady();
		if (bCsvDone || Now - FinishingSince > 10.0)
		{
			if (CsvWritten.IsValid())
			{
				if (CsvWritten.IsReady())
				{
					CsvPath = CsvWritten.Get();
				}
				else
				{
					Problems.Add(TEXT("the CSV profile did not finish writing within 10 s"));
				}
				CsvWritten = TSharedFuture<FString>();
			}
			ExitCode = Problems.Num() ? 1 : 0;
			if (Pass == 0 && !OutDir.IsEmpty() && !WriteJson(FPaths::Combine(OutDir, TEXT("run.json")), RunSummary()))
			{
				ExitCode = 3;
			}
			UE_LOG(LogTemp, Display, TEXT("RAC_PLAYTEST_PASS_DONE pass=%d problems=%d exit=%d"), Pass, Problems.Num(), ExitCode);
			++Pass;
			if (bQuitAfterPass)
			{
				Quit(ExitCode);
			}
			else
			{
				ScenarioIndex = 0;
				Phase = EPhase::Reset;
			}
		}
		break;
	}
	default:
		break;
	}
	ShowStatus();
}

void ARACMotionPlaytestDirector::FinishScenario(const FString& Problem)
{
	const FScenario& S = Scenarios[ScenarioIndex];
	bRecording = false;
	FWritten Item;
	Item.Name = S.Name;
	Item.Pass = Pass;
	Item.StartTick = RequestTick;
	Item.ExitTick = ExitTick;
	Item.Problem = Problem;
	const URACMotionPerformer* Performer = Character->Performer;
	if (Performer->GetExits().Num() > FirstExit)
	{
		Item.ExitBy = Performer->GetExits()[FirstExit].By;
	}
	if (Pass == 0 && !OutDir.IsEmpty())
	{
		Item.Trace = FString::Printf(TEXT("traces/%02d-%s-%dhz.json"), ScenarioIndex + 1, *S.Name, Hz);
		if (!WriteJson(FPaths::Combine(OutDir, Item.Trace), ScenarioTrace(Problem)))
		{
			Problems.Add(FString::Printf(TEXT("%s: the trace did not write"), *S.Name));
		}
	}
	if (!Problem.IsEmpty())
	{
		Problems.Add(FString::Printf(TEXT("%s: %s"), *S.Name, *Problem));
	}
	if (Pass == 0)
	{
		Written.Add(Item);
	}
	LastScenarioLine = FString::Printf(TEXT("Last: %s exited by %s on +%lld"), *S.Name, Item.ExitBy.IsEmpty() ? TEXT("nothing") : *Item.ExitBy,
		ExitTick >= 0 ? ExitTick - RequestTick : -1);
	TRACE_BOOKMARK(TEXT("RAC playtest %s end"), *S.Name);
	UE_LOG(LogTemp, Display, TEXT("RAC_PLAYTEST_SCENARIO_DONE %s exit=%s exit_tick=%lld problem=%s"), *S.Name, *Item.ExitBy, ExitTick, *Problem);
	++ScenarioIndex;
	if (ScenarioIndex >= Scenarios.Num())
	{
		FinishPass();
	}
	else
	{
		Phase = EPhase::Reset;
	}
}

void ARACMotionPlaytestDirector::FinishPass()
{
#if CSV_PROFILER
	if (bCsvStarted && FCsvProfiler::Get())
	{
		CsvWritten = FCsvProfiler::Get()->EndCapture();
		bCsvStarted = false;
	}
#endif
	FinishingSince = FPlatformTime::Seconds();
	Phase = EPhase::Finishing;
}

FString ARACMotionPlaytestDirector::ClipTime(int64 Ticks) const
{
	return FracText({Ticks, Hz});
}

TSharedRef<FJsonObject> ARACMotionPlaytestDirector::ScenarioTrace(const FString& Problem) const
{
	const FScenario& S = Scenarios[ScenarioIndex];
	const URACMotionPerformer* Performer = Character->Performer;
	// The performer sets its start tick when it takes the request; a refused request leaves the last one.
	const bool bStarted = Performer->GetStartTick() == RequestTick;
	const int64 Start = bStarted ? Performer->GetStartTick() : RequestTick;
	TMap<int64, double> TimeOfTick;
	for (const FTickSample& F : Frames)
	{
		TimeOfTick.Add(F.Tick, F.GameTime);
	}

	TSharedRef<FJsonObject> Trace = MakeShared<FJsonObject>();
	Trace->SetStringField(TEXT("schema"), TraceSchema);
	Trace->SetStringField(TEXT("test"), S.Test);
	Trace->SetStringField(TEXT("case"), S.Name);
	Trace->SetNumberField(TEXT("tick_hz"), Hz);
	Trace->SetStringField(TEXT("simulation"), FString::Printf(TEXT("cooked %s game, rendering on (%s), engine fixed frame rate %d Hz"),
		LexToString(FApp::GetBuildConfiguration()), GDynamicRHI ? GDynamicRHI->GetName() : TEXT("no RHI"), Hz));
	Trace->SetStringField(TEXT("clip"), ClipId);
	TSharedRef<FJsonObject> ClipsField = MakeShared<FJsonObject>();
	ClipsField->SetStringField(ClipId, FString::Printf(TEXT("r%d %s"), ClipRevision, *Clip->GetPathName()));
	Trace->SetObjectField(TEXT("clips"), ClipsField);
	Trace->SetStringField(TEXT("package_id"), PackageId);
	Trace->SetStringField(TEXT("content_sha256"), ContentSha256);
	Trace->SetStringField(TEXT("root_motion"), RootMotion);
	Trace->SetStringField(TEXT("look"), S.Look);
	if (S.Stop != EStop::None)
	{
		Trace->SetObjectField(TEXT("at"), FractionObject({S.StopNumerator, S.StopDenominator}));
		Trace->SetNumberField(TEXT("at_s"), AsDouble({S.StopNumerator, S.StopDenominator}));
		Trace->SetStringField(TEXT("by"), S.Stop == EStop::Cancel ? TEXT("cancel") : TEXT("interrupted"));
		Trace->SetNumberField(TEXT("stop_tick"), StopTick);
	}

	TSharedRef<FJsonObject> Playback = MakeShared<FJsonObject>();
	Playback->SetNumberField(TEXT("start_tick"), Start);
	Playback->SetNumberField(TEXT("end_tick"), bStarted ? Performer->GetEndTick() : -1);
	TArray<TSharedPtr<FJsonValue>> Fired, Native, Releases, Exits, Refusals;
	for (int32 i = FirstFired; i < Performer->GetFired().Num(); ++i)
	{
		const FRACMotionFired& Item = Performer->GetFired()[i];
		TSharedRef<FJsonObject> Entry = MakeShared<FJsonObject>();
		Entry->SetStringField(TEXT("name"), Item.Name.ToString());
		Entry->SetStringField(TEXT("kind"), KindName(Item.Kind));
		Entry->SetNumberField(TEXT("tick"), Item.Tick);
		Entry->SetNumberField(TEXT("scheduled_tick"), Item.ScheduledTick);
		Entry->SetStringField(TEXT("clip_time_s"), ClipTime(Item.Tick - Start));
		if (const double* GameTime = TimeOfTick.Find(Item.Tick))
		{
			Entry->SetNumberField(TEXT("game_time_s"), *GameTime);
		}
		Fired.Add(MakeShared<FJsonValueObject>(Entry));
	}
	for (const TPair<FName, int64>& Item : NativeNotifies)
	{
		// What the interrupting montage dispatches after the exit is not this playback's.
		if (ExitTick >= 0 && Item.Value > ExitTick)
		{
			continue;
		}
		TSharedRef<FJsonObject> Entry = MakeShared<FJsonObject>();
		Entry->SetStringField(TEXT("name"), Item.Key.ToString());
		Entry->SetNumberField(TEXT("tick"), Item.Value);
		Native.Add(MakeShared<FJsonValueObject>(Entry));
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
	for (int32 i = FirstRefusal; i < Performer->GetRefusals().Num(); ++i)
	{
		Refusals.Add(MakeShared<FJsonValueString>(Performer->GetRefusals()[i]));
	}
	Playback->SetArrayField(TEXT("fired"), Fired);
	Playback->SetArrayField(TEXT("engine_notifies"), Native);
	Playback->SetArrayField(TEXT("contact_released"), Releases);
	Playback->SetArrayField(TEXT("exits"), Exits);
	Trace->SetObjectField(TEXT("playback"), Playback);
	Trace->SetArrayField(TEXT("refusals"), Refusals);

	TSharedRef<FJsonObject> MoveField = MakeShared<FJsonObject>();
	MoveField->SetNumberField(TEXT("speed_cm_s"), S.MoveSpeedCmS);
	MoveField->SetField(TEXT("direction"), Vec(S.MoveDirection));
	MoveField->SetNumberField(TEXT("input_ticks"), MoveInputTicks);
	Trace->SetObjectField(TEXT("move"), MoveField);
	TSharedRef<FJsonObject> WarpField = MakeShared<FJsonObject>();
	WarpField->SetBoolField(TEXT("requested"), S.bWarp);
	WarpField->SetBoolField(TEXT("applied"), S.bWarp && Performer->WasWarpApplied());
	if (S.bWarp)
	{
		WarpField->SetField(TEXT("target"), Vec(WarpTarget));
		WarpField->SetNumberField(TEXT("bound_cm"), S.MaxWarpCm);
		if (Performer->GetNaturalEnd().IsSet())
		{
			WarpField->SetField(TEXT("natural_end"), Vec(Performer->GetNaturalEnd().GetValue()));
		}
	}
	Trace->SetObjectField(TEXT("warp"), WarpField);
	Trace->SetStringField(TEXT("effector_bone"), EffectorBone.ToString());
	Trace->SetStringField(TEXT("root_bone"), RootBone.ToString());

	TArray<TSharedPtr<FJsonValue>> FrameValues;
	for (const FTickSample& F : Frames)
	{
		TSharedRef<FJsonObject> Entry = MakeShared<FJsonObject>();
		Entry->SetNumberField(TEXT("tick"), F.Tick);
		Entry->SetNumberField(TEXT("game_time_s"), F.GameTime);
		Entry->SetNumberField(TEXT("game_dt_s"), F.GameDelta);
		Entry->SetNumberField(TEXT("app_dt_s"), F.AppDelta);
		Entry->SetNumberField(TEXT("wall_ms"), F.WallMs);
		Entry->SetNumberField(TEXT("game_thread_ms"), F.GameThreadMs);
		Entry->SetNumberField(TEXT("render_thread_ms"), F.RenderThreadMs);
		Entry->SetNumberField(TEXT("rhi_thread_ms"), F.RHIThreadMs);
		Entry->SetNumberField(TEXT("gpu_ms"), F.GPUMs);
		Entry->SetField(TEXT("capsule"), Vec(F.Capsule));
		Entry->SetField(TEXT("root_component"), Vec(F.RootComponent));
		Entry->SetField(TEXT("hand"), Vec(F.Hand));
		Entry->SetField(TEXT("knob"), Vec(F.Knob));
		Entry->SetBoolField(TEXT("active"), F.bActive);
		Entry->SetBoolField(TEXT("contact_open"), F.bContactOpen);
		Entry->SetBoolField(TEXT("prop_attached"), F.bPropAttached);
		Entry->SetBoolField(TEXT("ik_enabled"), F.bIK);
		Entry->SetBoolField(TEXT("move_input"), F.bMoveInput);
		Entry->SetNumberField(TEXT("ik_alpha"), F.IKAlpha);
		Entry->SetNumberField(TEXT("curve"), F.Curve);
		Entry->SetNumberField(TEXT("montage_position"), F.MontagePosition);
		Entry->SetNumberField(TEXT("montage_weight"), F.MontageWeight);
		FrameValues.Add(MakeShared<FJsonValueObject>(Entry));
	}
	Trace->SetArrayField(TEXT("frames"), FrameValues);
	if (Problem.IsEmpty())
	{
		Trace->SetField(TEXT("problem"), MakeShared<FJsonValueNull>());
	}
	else
	{
		Trace->SetStringField(TEXT("problem"), Problem);
	}
	return Trace;
}

TSharedRef<FJsonObject> ARACMotionPlaytestDirector::RunSummary() const
{
	TSharedRef<FJsonObject> Run = MakeShared<FJsonObject>();
	Run->SetStringField(TEXT("schema"), RunSchema);
	Run->SetStringField(TEXT("engine"), FEngineVersion::Current().ToString());
	Run->SetStringField(TEXT("build_configuration"), LexToString(FApp::GetBuildConfiguration()));
	Run->SetBoolField(TEXT("cooked"), FPlatformProperties::RequiresCookedData());
	Run->SetStringField(TEXT("rhi"), GDynamicRHI ? GDynamicRHI->GetName() : TEXT(""));
	Run->SetStringField(TEXT("gpu_adapter"), GRHIAdapterName);
	if (GEngine && GEngine->GameViewport && GEngine->GameViewport->Viewport)
	{
		const FIntPoint Size = GEngine->GameViewport->Viewport->GetSizeXY();
		Run->SetField(TEXT("viewport"), MakeShared<FJsonValueArray>(TArray<TSharedPtr<FJsonValue>>{Num(Size.X), Num(Size.Y)}));
	}
	Run->SetNumberField(TEXT("tick_hz"), Hz);
	TSharedRef<FJsonObject> Timing = MakeShared<FJsonObject>();
	Timing->SetStringField(TEXT("method"), TEXT("UEngine::bUseFixedFrameRate with FixedFrameRate = tick_hz, set by the director at BeginPlay: game time advances exactly 1/Hz per frame and frames are paced to real time"));
	Timing->SetBoolField(TEXT("use_fixed_frame_rate"), GEngine && GEngine->bUseFixedFrameRate);
	Timing->SetNumberField(TEXT("fixed_frame_rate"), GEngine ? GEngine->FixedFrameRate : 0.0);
	Timing->SetBoolField(TEXT("use_fixed_time_step"), FApp::UseFixedTimeStep());
	Timing->SetStringField(TEXT("r.VSync"), CVarText(TEXT("r.VSync")));
	Timing->SetStringField(TEXT("t.MaxFPS"), CVarText(TEXT("t.MaxFPS")));
	Timing->SetStringField(TEXT("a.ParallelAnimUpdate"), CVarText(TEXT("a.ParallelAnimUpdate")));
	Timing->SetStringField(TEXT("a.ParallelAnimEvaluation"), CVarText(TEXT("a.ParallelAnimEvaluation")));
	Timing->SetStringField(TEXT("windows_power_throttling"), PowerThrottling);
	Run->SetObjectField(TEXT("timing"), Timing);

	TSharedRef<FJsonObject> ClipField = MakeShared<FJsonObject>();
	ClipField->SetStringField(TEXT("id"), ClipId);
	ClipField->SetNumberField(TEXT("revision"), ClipRevision);
	ClipField->SetStringField(TEXT("package_id"), PackageId);
	ClipField->SetStringField(TEXT("content_sha256"), ContentSha256);
	ClipField->SetStringField(TEXT("asset"), Clip ? Clip->GetPathName() : FString());
	ClipField->SetStringField(TEXT("root_motion"), RootMotion);
	ClipField->SetObjectField(TEXT("duration_s"), FractionObject({DurationNumerator, DurationDenominator}));
	ClipField->SetStringField(TEXT("effector_bone"), EffectorBone.ToString());
	Run->SetObjectField(TEXT("clip"), ClipField);
	TArray<TSharedPtr<FJsonValue>> Available;
	for (UAnimSequence* Candidate : Clips)
	{
		const URACMotionClipData* Data = Candidate ? Candidate->GetAssetUserData<URACMotionClipData>() : nullptr;
		TSharedRef<FJsonObject> Entry = MakeShared<FJsonObject>();
		Entry->SetStringField(TEXT("asset"), Candidate ? Candidate->GetPathName() : FString());
		Entry->SetBoolField(TEXT("package_data"), Data != nullptr);
		if (Data)
		{
			Entry->SetStringField(TEXT("id"), Data->ClipId);
			Entry->SetNumberField(TEXT("revision"), Data->Revision);
			Entry->SetStringField(TEXT("package_id"), Data->PackageId);
			Entry->SetStringField(TEXT("content_sha256"), Data->ContentSha256);
		}
		Available.Add(MakeShared<FJsonValueObject>(Entry));
	}
	Run->SetArrayField(TEXT("available_clips"), Available);
	TSharedRef<FJsonObject> Stage = MakeShared<FJsonObject>();
	Stage->SetStringField(TEXT("rig"), Rig ? Rig->GetPathName() : FString());
	Stage->SetField(TEXT("anchor_surface_normal"), Vec(AnchorSurfaceNormal));
	Stage->SetStringField(TEXT("anchor_surface_source"), AnchorSurfaceSource);
	Stage->SetBoolField(TEXT("door"), Door != nullptr);
	Stage->SetBoolField(TEXT("knob"), Knob != nullptr);
	Stage->SetStringField(TEXT("stance"), TEXT("the clip's first frame, held as the base pose between scenarios (the package carries no idle)"));
	Run->SetObjectField(TEXT("stage"), Stage);

	TArray<TSharedPtr<FJsonValue>> ScenarioValues;
	for (const FWritten& Item : Written)
	{
		TSharedRef<FJsonObject> Entry = MakeShared<FJsonObject>();
		Entry->SetStringField(TEXT("name"), Item.Name);
		Entry->SetStringField(TEXT("trace"), Item.Trace);
		Entry->SetNumberField(TEXT("request_tick"), Item.StartTick);
		Entry->SetNumberField(TEXT("exit_tick"), Item.ExitTick);
		Entry->SetStringField(TEXT("exit_by"), Item.ExitBy);
		Entry->SetStringField(TEXT("problem"), Item.Problem);
		ScenarioValues.Add(MakeShared<FJsonValueObject>(Entry));
	}
	Run->SetArrayField(TEXT("scenarios"), ScenarioValues);
	TArray<TSharedPtr<FJsonValue>> ProblemValues;
	for (const FString& Problem : Problems)
	{
		ProblemValues.Add(MakeShared<FJsonValueString>(Problem));
	}
	Run->SetArrayField(TEXT("problems"), ProblemValues);
	Run->SetBoolField(TEXT("completed"), Problems.Num() == 0 && Written.Num() == Scenarios.Num());
	Run->SetStringField(TEXT("csv"), CsvPath);
	Run->SetNumberField(TEXT("exit_code"), ExitCode);
	Run->SetStringField(TEXT("verdict"), TEXT("none: this run measures; how the motion looks is a person's verdict"));
	return Run;
}

bool ARACMotionPlaytestDirector::WriteJson(const FString& Path, const TSharedRef<FJsonObject>& Object) const
{
	FString Text;
	const TSharedRef<TJsonWriter<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>> Writer = TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Text);
	if (!FJsonSerializer::Serialize(Object, Writer))
	{
		return false;
	}
	IFileManager::Get().MakeDirectory(*FPaths::GetPath(Path), true);
	return FFileHelper::SaveStringToFile(Text, *Path, FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM);
}

void ARACMotionPlaytestDirector::ShowStatus()
{
	if (!GEngine)
	{
		return;
	}
	TArray<TPair<FString, FColor>> Lines;
	const bool bPaused = GetWorld() && GetWorld()->IsPaused();
	Lines.Add({FString::Printf(TEXT("RAC motion playtest  |  %s  clip %s r%d  |  fixed %d Hz  |  pass %d%s"), *PackageId, *ClipId, ClipRevision, Hz,
		Pass + 1, bPaused ? TEXT("  |  PAUSED") : TEXT("")), FColor::White});
	if (Scenarios.IsValidIndex(ScenarioIndex) && Character)
	{
		const FScenario& S = Scenarios[ScenarioIndex];
		const URACMotionPerformer* Performer = Character->Performer;
		Lines.Add({FString::Printf(TEXT("Scenario %d/%d: %s"), ScenarioIndex + 1, Scenarios.Num(), *S.Name), FColor::Cyan});
		Lines.Add({S.Look, FColor(200, 220, 255)});
		if (Phase == EPhase::Playing || Phase == EPhase::Tail)
		{
			const int64 Elapsed = Performer->TickIndex - 1 - RequestTick;
			Lines.Add({FString::Printf(TEXT("Tick +%lld (%.3f s of %.3f s)   contact %s   knob %s"), Elapsed, double(Elapsed) / Hz,
				AsDouble({DurationNumerator, DurationDenominator}), Performer->IsContactOpen() ? TEXT("HELD") : TEXT("free"),
				Performer->IsPropAttached() ? TEXT("in hand") : TEXT("loose")), FColor::White});
			FString FiredText;
			for (int32 i = FirstFired; i < Performer->GetFired().Num(); ++i)
			{
				const FRACMotionFired& Item = Performer->GetFired()[i];
				FiredText += FString::Printf(TEXT("%s%s on +%lld"), FiredText.IsEmpty() ? TEXT("") : TEXT(",  "), *Item.Name.ToString(), Item.Tick - RequestTick);
			}
			Lines.Add({TEXT("Fired: ") + (FiredText.IsEmpty() ? FString(TEXT("nothing yet")) : FiredText), FColor::Yellow});
			if (Performer->GetExits().Num() > FirstExit)
			{
				const FRACMotionExit& Exit = Performer->GetExits()[FirstExit];
				Lines.Add({FString::Printf(TEXT("Exit: %s on +%lld"), *Exit.By, Exit.Tick - RequestTick), FColor::Orange});
			}
			else
			{
				Lines.Add({TEXT("Exit: still playing"), FColor::Orange});
			}
			if (Performer->GetRefusals().Num() > FirstRefusal)
			{
				Lines.Add({TEXT("Refused: ") + Performer->GetRefusals().Last(), FColor(255, 160, 160)});
			}
			else
			{
				Lines.Add({TEXT("Refused: nothing"), FColor(160, 160, 160)});
			}
		}
		else
		{
			Lines.Add({TEXT("Resetting the stance"), FColor::White});
			Lines.Add({LastScenarioLine, FColor::Yellow});
			Lines.Add({TEXT(""), FColor::Orange});
			Lines.Add({TEXT(""), FColor(160, 160, 160)});
		}
	}
	Lines.Add({FString::Printf(TEXT("Frame %.1f ms   GPU %.1f ms"), LastWallMs, FPlatformTime::ToMilliseconds(RHIGetGPUFrameCycles(0))), FColor(160, 160, 160)});
	if (Problems.Num())
	{
		Lines.Add({TEXT("Problem: ") + Problems.Last(), FColor::Red});
	}
	if (bInteractive)
	{
		Lines.Add({TEXT("C: change camera    Space: pause    Esc: quit"), FColor(160, 160, 160)});
	}
	Lines.Add({TEXT("This screen measures; it does not judge. Whether the motion looks right is your call."), FColor(160, 160, 160)});
	for (int32 i = 0; i < 12; ++i)
	{
		const FString Text = Lines.IsValidIndex(i) ? Lines[i].Key : FString(TEXT(" "));
		const FColor Color = Lines.IsValidIndex(i) ? Lines[i].Value : FColor::White;
		GEngine->AddOnScreenDebugMessage(StatusKey + uint64(i), 3600.f, Color, Text, false, FVector2D(1.2f, 1.2f));
	}
}

void ARACMotionPlaytestDirector::Fail(const FString& Problem, int32 Code)
{
	UE_LOG(LogTemp, Error, TEXT("RAC_PLAYTEST_FAILED %s"), *Problem);
	ExitCode = Code;
	Phase = EPhase::Done;
	if (!OutDir.IsEmpty())
	{
		WriteJson(FPaths::Combine(OutDir, TEXT("run.json")), RunSummary());
	}
	if (bQuitAfterPass)
	{
		Quit(Code);
	}
}

void ARACMotionPlaytestDirector::Quit(int32 Code)
{
	bQuitRequested = true;
	UE_LOG(LogTemp, Display, TEXT("RAC_PLAYTEST_EXIT %d"), Code);
	FPlatformMisc::RequestExitWithStatus(false, uint8(FMath::Clamp(Code, 0, 255)));
}

void ARACMotionPlaytestDirector::NextCamera()
{
	if (Cameras.Num())
	{
		CameraIndex = (CameraIndex + 1) % Cameras.Num();
		ViewThroughCamera();
	}
}

void ARACMotionPlaytestDirector::TogglePause()
{
	UGameplayStatics::SetGamePaused(this, !UGameplayStatics::IsGamePaused(this));
}

void ARACMotionPlaytestDirector::QuitByKey()
{
	Quit(0);
}
