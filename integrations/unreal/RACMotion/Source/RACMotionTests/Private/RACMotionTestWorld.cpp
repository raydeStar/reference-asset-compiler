// SPDX-License-Identifier: MIT
#include "RACMotionTestWorld.h"

#include "Animation/AnimSequence.h"
#include "Components/BoxComponent.h"
#include "Components/SkeletalMeshComponent.h"
#include "Engine/Engine.h"
#include "Engine/SkeletalMesh.h"
#include "Engine/World.h"
#include "GameFramework/WorldSettings.h"
#include "HAL/FileManager.h"
#include "HAL/IConsoleManager.h"
#include "Misc/App.h"
#include "Misc/CommandLine.h"
#include "Misc/FileHelper.h"
#include "Misc/Paths.h"
#include "RACMotionCharacter.h"
#include "RACMotionPerformer.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"

FRACImportedPackage FRACImportedPackage::Load(const TMap<FString, int32>& Pinned)
{
	FRACImportedPackage Out;
	const FString Path = FPaths::Combine(FPaths::ProjectSavedDir(), TEXT("RACMotion"), TEXT("registry.json"));
	FString Text;
	if (!FFileHelper::LoadFileToString(Text, *Path))
	{
		Out.Problem = TEXT("no registry: import a motion package first (scripts/ue5/motion_package_import.py)");
		return Out;
	}
	TSharedPtr<FJsonObject> Registry;
	if (!FJsonSerializer::Deserialize(TJsonReaderFactory<>::Create(Text), Registry) || !Registry.IsValid()
		|| Registry->GetStringField(TEXT("schema")) != TEXT("reference-asset-compiler.motion-registry.v1"))
	{
		Out.Problem = TEXT("the registry is not reference-asset-compiler.motion-registry.v1");
		return Out;
	}
	const TSharedPtr<FJsonObject>* Rig = nullptr;
	if (!Registry->TryGetObjectField(TEXT("rig"), Rig) || !Rig)
	{
		Out.Problem = TEXT("the registry has no rig");
		return Out;
	}
	Out.Mesh = LoadObject<USkeletalMesh>(nullptr, *(*Rig)->GetStringField(TEXT("asset")));
	const TSharedPtr<FJsonObject>* Clips = nullptr;
	if (!Registry->TryGetObjectField(TEXT("clips"), Clips) || !Clips)
	{
		Out.Problem = TEXT("the registry has no clips");
		return Out;
	}
	for (const auto& Pair : (*Clips)->Values)
	{
		const FString Id(Pair.Key);
		const int32* Pin = Pinned.Find(Id);
		int32 Best = -1;
		FString Asset;
		for (const TSharedPtr<FJsonValue>& Entry : Pair.Value->AsObject()->GetArrayField(TEXT("revisions")))
		{
			const int32 Number = Entry->AsObject()->GetIntegerField(TEXT("revision"));
			if ((Pin && Number == *Pin) || (!Pin && Number > Best))
			{
				Best = Number;
				Asset = Entry->AsObject()->GetStringField(TEXT("asset"));
			}
		}
		if (Best >= 0)
		{
			Out.Clips.Add(Id, LoadObject<UAnimSequence>(nullptr, *Asset));
			Out.Revisions.Add(Id, Best);
			Out.Paths.Add(Id, Asset);
		}
	}
	if (!Out.Mesh)
	{
		Out.Problem = TEXT("the rig asset in the registry does not load");
	}
	return Out;
}

FRACTestWorld::FRACTestWorld(int32 InTickHz)
	: TickHz(InTickHz)
{
	// One thread, one order: the trace must not depend on worker scheduling.
	for (const TCHAR* Name : {TEXT("a.ParallelAnimUpdate"), TEXT("a.ParallelAnimEvaluation"), TEXT("a.ParallelAnimInterpolation")})
	{
		if (IConsoleVariable* Variable = IConsoleManager::Get().FindConsoleVariable(Name))
		{
			SavedCVars.Add({Name, Variable->GetString()});
			Variable->Set(TEXT("0"), ECVF_SetByCode);
		}
	}
	// The engine's own test world: a game instance, a game mode and begun play, ticked by hand.
	if (!Wrapper.CreateTestWorld(EWorldType::Game) || !Wrapper.BeginPlayInTestWorld())
	{
		return;
	}
	World = Wrapper.GetTestWorld();
	AActor* Floor = World->SpawnActor<AActor>(AActor::StaticClass(), FTransform::Identity);
	UBoxComponent* Box = NewObject<UBoxComponent>(Floor, TEXT("Floor"));
	Box->SetBoxExtent(FVector(20000.f, 20000.f, 50.f));
	Box->SetCollisionProfileName(TEXT("BlockAll"));
	Floor->SetRootComponent(Box);
	Box->RegisterComponent();
	Box->SetWorldLocation(FVector(0.f, 0.f, -50.f));
}

FRACTestWorld::~FRACTestWorld()
{
	Wrapper.EndPlayInTestWorld();
	Wrapper.DestroyTestWorld(true);
	for (const TPair<FString, FString>& Saved : SavedCVars)
	{
		if (IConsoleVariable* Variable = IConsoleManager::Get().FindConsoleVariable(*Saved.Key))
		{
			Variable->Set(*Saved.Value, ECVF_SetByCode);
		}
	}
}

ARACMotionCharacter* FRACTestWorld::SpawnCharacter(USkeletalMesh* Mesh, const FVector& Feet)
{
	FActorSpawnParameters Parameters;
	Parameters.SpawnCollisionHandlingOverride = ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
	ARACMotionCharacter* Character = World->SpawnActor<ARACMotionCharacter>(
		Feet + FVector(0.f, 0.f, 88.f + 0.5f), FRotator::ZeroRotator, Parameters);
	Character->UseMesh(Mesh);
	Character->Performer->TickHz = TickHz;
	return Character;
}

void FRACTestWorld::Tick()
{
	const float Delta = Dt();
	FApp::SetDeltaTime(Delta);
	FApp::SetCurrentTime(FApp::GetCurrentTime() + Delta);
	Wrapper.TickTestWorld(Delta);
}

namespace RACMotionTrace
{
	TSharedRef<FJsonObject> Vec(const FVector& V)
	{
		TSharedRef<FJsonObject> Out = MakeShared<FJsonObject>();
		Out->SetNumberField(TEXT("x"), V.X);
		Out->SetNumberField(TEXT("y"), V.Y);
		Out->SetNumberField(TEXT("z"), V.Z);
		return Out;
	}

	TSharedRef<FJsonValue> VecValue(const FVector& V)
	{
		return MakeShared<FJsonValueArray>(TArray<TSharedPtr<FJsonValue>>{
			MakeShared<FJsonValueNumber>(V.X), MakeShared<FJsonValueNumber>(V.Y), MakeShared<FJsonValueNumber>(V.Z)});
	}

	bool Write(const FString& Name, const TSharedRef<FJsonObject>& Trace)
	{
		FString Directory;
		if (!FParse::Value(FCommandLine::Get(), TEXT("RACMotionTraceDir="), Directory) || Directory.IsEmpty())
		{
			return false;
		}
		IFileManager::Get().MakeDirectory(*Directory, true);
		FString Text;
		const TSharedRef<TJsonWriter<>> Writer = TJsonWriterFactory<>::Create(&Text);
		FJsonSerializer::Serialize(Trace, Writer);
		return FFileHelper::SaveStringToFile(Text, *FPaths::Combine(Directory, Name + TEXT(".json")),
			FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM);
	}

	FVector BoneWorld(const ARACMotionCharacter* Character, FName Bone)
	{
		return Character->GetMesh()->GetSocketTransform(Bone, RTS_World).GetLocation();
	}

	FVector BoneComponent(const ARACMotionCharacter* Character, FName Bone)
	{
		return Character->GetMesh()->GetSocketTransform(Bone, RTS_Component).GetLocation();
	}
}
