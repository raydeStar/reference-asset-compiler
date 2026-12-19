// SPDX-License-Identifier: MIT
#pragma once

#include "CoreMinimal.h"
#include "Async/Future.h"
#include "GameFramework/Actor.h"
#include "GameFramework/GameModeBase.h"
#include "RACMotionPlaytestDirector.generated.h"

class ACameraActor;
class AStaticMeshActor;
class ARACMotionCharacter;
class FJsonObject;
class UAnimSequence;
class UMaterialInstanceDynamic;
class UMaterialInterface;
class USkeletalMesh;
class UStaticMesh;

/** No pawn: the playtest director owns the one character and the camera. */
UCLASS()
class RACMOTIONPLAYTEST_API ARACMotionPlaytestGameMode : public AGameModeBase
{
	GENERATED_BODY()

public:
	ARACMotionPlaytestGameMode(const FObjectInitializer& ObjectInitializer);
};

namespace RACMotionPlaytest
{
	enum class EStop : uint8
	{
		None,
		Cancel,
		Interrupt
	};

	enum class EPhase : uint8
	{
		Setup,
		Warmup,
		Reset,
		Settle,
		Playing,
		Tail,
		Finishing,
		Done
	};

	/** One scripted playback of the clip, matched to a headless RAC.Motion test where a cooked game can run it. */
	struct FScenario
	{
		FString Name;
		/** RAC.Playtest.Performance | Move | Warp | Exit: the trace's test name. */
		FString Test;
		/** What a person watching should look at. */
		FString Look;
		EStop Stop = EStop::None;
		/** The stop time as an exact fraction of a second after the start. */
		int64 StopNumerator = 0;
		int64 StopDenominator = 1;
		double MoveSpeedCmS = 0.0;
		FVector MoveDirection = FVector::ZeroVector;
		bool bWarp = false;
		FVector WarpOffset = FVector::ZeroVector;
		double MaxWarpCm = 0.0;
		/** How long to keep recording after the exit. */
		double TailSeconds = 0.25;
	};

	/** What one fixed tick looked like, sampled after the performer ticked. */
	struct FTickSample
	{
		int64 Tick = 0;
		double GameTime = 0.0;
		double GameDelta = 0.0;
		double AppDelta = 0.0;
		double WallMs = 0.0;
		double GameThreadMs = 0.0;
		double RenderThreadMs = 0.0;
		double RHIThreadMs = 0.0;
		double GPUMs = 0.0;
		FVector Capsule = FVector::ZeroVector;
		FVector RootComponent = FVector::ZeroVector;
		FVector Hand = FVector::ZeroVector;
		FVector Knob = FVector::ZeroVector;
		bool bActive = false;
		bool bContactOpen = false;
		bool bPropAttached = false;
		bool bIK = false;
		bool bMoveInput = false;
		float IKAlpha = 0.f;
		float Curve = 0.f;
		float MontagePosition = -1.f;
		float MontageWeight = 0.f;
	};

	/** A scenario as run.json lists it. */
	struct FWritten
	{
		FString Name;
		FString Trace;
		int32 Pass = 0;
		int64 StartTick = -1;
		int64 ExitTick = -1;
		FString ExitBy;
		FString Problem;
	};
}

/**
 * Plays one imported motion-package clip in a cooked game, on the RACMotion performer and
 * character, through a fixed list of scenarios: the performance played through, the
 * controller moving the capsule while it plays, a warp request, cancellations before,
 * during and after the contact and on the very tick an event is due, and an interruption.
 *
 * It sets the engine's fixed frame rate to -RACPlaytestHz=<30|60|120> (every frame is one
 * tick of exactly 1/Hz game seconds, paced to real time), ticks after the performer, and
 * writes one JSON trace per scenario to -RACPlaytestOut=<dir>/traces in the shape
 * scripts/ue5/motion_trace_check.py replays, plus run.json and a CSV profile of the frames.
 * -RACPlaytestQuit exits after one pass; without it the scenarios loop for a person to watch.
 * It records numbers only. Whether the motion looks right is a person's verdict.
 */
UCLASS()
class RACMOTIONPLAYTEST_API ARACMotionPlaytestDirector : public AActor
{
	GENERATED_BODY()

public:
	ARACMotionPlaytestDirector(const FObjectInitializer& ObjectInitializer);

	/** The imported rig (the registry's /Game/RACMotion/Rig/Rig). */
	UPROPERTY(EditAnywhere, Category = "RAC Motion Playtest")
	TObjectPtr<USkeletalMesh> Rig;

	/** Every imported clip revision; the director plays one (-RACPlaytestClip, -RACPlaytestRevision, else the newest with a contact). */
	UPROPERTY(EditAnywhere, Category = "RAC Motion Playtest")
	TArray<TObjectPtr<UAnimSequence>> Clips;

	/** A unit cube for the stand-in door. */
	UPROPERTY(EditAnywhere, Category = "RAC Motion Playtest")
	TObjectPtr<UStaticMesh> BlockMesh;

	/** A unit sphere for the anchor knob (the prop the contact holds). */
	UPROPERTY(EditAnywhere, Category = "RAC Motion Playtest")
	TObjectPtr<UStaticMesh> KnobMesh;

	UPROPERTY(EditAnywhere, Category = "RAC Motion Playtest")
	TObjectPtr<UMaterialInterface> MarkerMaterial;

	/** The anchor surface's outward normal in the actor's component space, from the package's interaction receipt; zero: no door. */
	UPROPERTY(EditAnywhere, Category = "RAC Motion Playtest")
	FVector AnchorSurfaceNormal = FVector::ZeroVector;

	/** Which receipt the normal came from. */
	UPROPERTY(EditAnywhere, Category = "RAC Motion Playtest")
	FString AnchorSurfaceSource;

	virtual void BeginPlay() override;
	virtual void EndPlay(const EEndPlayReason::Type Reason) override;
	virtual void Tick(float DeltaSeconds) override;

private:
	bool Setup();
	bool PickClip();
	void BuildScenarios();
	void SpawnStage();
	void ViewThroughCamera();
	void ResetForScenario();
	void StartScenario();
	void FinishScenario(const FString& Problem);
	void FinishPass();
	void Record();
	void ShowStatus();
	void HoldStance();
	void Fail(const FString& Problem, int32 Code);
	void Quit(int32 Code);
	void NextCamera();
	void TogglePause();
	void QuitByKey();
	FVector AnchorWorld() const;
	FString ClipTime(int64 Ticks) const;
	bool WriteJson(const FString& Path, const TSharedRef<FJsonObject>& Object) const;
	TSharedRef<FJsonObject> ScenarioTrace(const FString& Problem) const;
	TSharedRef<FJsonObject> RunSummary() const;

	UPROPERTY(Transient)
	TObjectPtr<ARACMotionCharacter> Character;

	UPROPERTY(Transient)
	TArray<TObjectPtr<ACameraActor>> Cameras;

	UPROPERTY(Transient)
	TObjectPtr<AStaticMeshActor> Knob;

	UPROPERTY(Transient)
	TObjectPtr<AStaticMeshActor> Door;

	UPROPERTY(Transient)
	TObjectPtr<AActor> Floor;

	UPROPERTY(Transient)
	TObjectPtr<UAnimSequence> Clip;

	UPROPERTY(Transient)
	TObjectPtr<UMaterialInstanceDynamic> KnobMaterial;

	int32 Hz = 60;
	FString OutDir;
	bool bQuitAfterPass = false;
	/** What became of the request that Windows not throttle this process's timers while its window is covered. */
	FString PowerThrottling;
	bool bInteractive = true;
	int32 CameraIndex = 0;
	FString ClipId;
	int32 ClipRevision = 0;
	FString PackageId;
	FString ContentSha256;
	FString RootMotion;
	FName RootBone;
	FName EffectorBone;
	FName OpensEvent;
	FName ClosesEvent;
	int64 DurationNumerator = 0;
	int64 DurationDenominator = 1;
	TArray<RACMotionPlaytest::FScenario> Scenarios;
	int32 ScenarioIndex = 0;
	int32 Pass = 0;
	RACMotionPlaytest::EPhase Phase = RACMotionPlaytest::EPhase::Setup;
	int32 Countdown = 0;
	int64 RequestTick = -1;
	int64 StopTick = -1;
	int64 ExitTick = -1;
	int32 FirstFired = 0;
	int32 FirstRelease = 0;
	int32 FirstExit = 0;
	int32 FirstRefusal = 0;
	int32 MoveInputTicks = 0;
	bool bStopIssued = false;
	bool bInputGiven = false;
	bool bRecording = false;
	FVector StartFeet = FVector::ZeroVector;
	FVector WarpTarget = FVector::ZeroVector;
	TArray<RACMotionPlaytest::FTickSample> Frames;
	TArray<TPair<FName, int64>> NativeNotifies;
	TArray<RACMotionPlaytest::FWritten> Written;
	TArray<FString> Problems;
	double LastWall = 0.0;
	double LastWallMs = 0.0;
	double FinishingSince = 0.0;
	int32 ExitCode = 0;
	bool bQuitRequested = false;
	bool bCsvStarted = false;
	FString CsvPath;
	TSharedFuture<FString> CsvWritten;
	FString LastScenarioLine;
};
