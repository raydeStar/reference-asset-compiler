// SPDX-License-Identifier: MIT
#pragma once

#include "CoreMinimal.h"
#include "Dom/JsonObject.h"
#include "Tests/AutomationCommon.h"

class ARACMotionCharacter;
class UAnimSequence;
class USkeletalMesh;
class UWorld;

/** The assets one package import produced, found through the consumer's registry. */
struct FRACImportedPackage
{
	USkeletalMesh* Mesh = nullptr;
	TMap<FString, UAnimSequence*> Clips;
	TMap<FString, int32> Revisions;
	TMap<FString, FString> Paths;
	FString Problem;

	/** Reads <Project>/Saved/RACMotion/registry.json; picks the highest revision of each clip unless pinned. */
	static FRACImportedPackage Load(const TMap<FString, int32>& Pinned);
};

/** A game world with a floor, ticked at a fixed rate with no rendering. */
class FRACTestWorld
{
public:
	explicit FRACTestWorld(int32 InTickHz);
	~FRACTestWorld();

	UWorld* Get() const { return World; }
	bool IsReady() const { return World != nullptr && !Wrapper.HasFailed(); }
	ARACMotionCharacter* SpawnCharacter(USkeletalMesh* Mesh, const FVector& Feet);
	/** Advances one fixed tick. */
	void Tick();
	float Dt() const { return 1.f / TickHz; }

	int32 TickHz;

private:
	FTestWorldWrapper Wrapper;
	UWorld* World = nullptr;
	TArray<TPair<FString, FString>> SavedCVars;
};

namespace RACMotionTrace
{
	TSharedRef<FJsonObject> Vec(const FVector& V);
	TSharedRef<FJsonValue> VecValue(const FVector& V);
	/** Writes <-RACMotionTraceDir>/<Name>.json; returns false when no directory was given. */
	bool Write(const FString& Name, const TSharedRef<FJsonObject>& Trace);
	FVector BoneWorld(const ARACMotionCharacter* Character, FName Bone);
	FVector BoneComponent(const ARACMotionCharacter* Character, FName Bone);
}
