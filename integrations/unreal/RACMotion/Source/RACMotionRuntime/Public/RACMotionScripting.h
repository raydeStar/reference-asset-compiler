// SPDX-License-Identifier: MIT
#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "RACMotionScripting.generated.h"

class UAnimationAsset;
class UAnimSequenceBase;
class URACMotionClipData;
class URACMotionEventNotify;
class USkeleton;

/** What the package consumer (scripts/ue5/motion_package_import.py) needs that Python cannot reach. */
UCLASS()
class RACMOTIONRUNTIME_API URACMotionScripting : public UBlueprintFunctionLibrary
{
	GENERATED_BODY()

public:
	/** The skeleton's bones in order, each bone's parent index (-1 for the root) and its local rest transform. */
	UFUNCTION(BlueprintCallable, Category = "RAC Motion")
	static void GetReferenceSkeleton(const USkeleton* Skeleton, TArray<FName>& Names, TArray<int32>& Parents, TArray<FTransform>& LocalRest);

	/** Replaces any package data on the asset with this one. */
	UFUNCTION(BlueprintCallable, Category = "RAC Motion")
	static bool SetClipData(UAnimationAsset* Asset, URACMotionClipData* Data);

	UFUNCTION(BlueprintCallable, Category = "RAC Motion")
	static URACMotionClipData* GetClipData(UAnimationAsset* Asset);

	/** Every RAC Motion Event on the animation and the float trigger time the engine stored for it. */
	UFUNCTION(BlueprintCallable, Category = "RAC Motion")
	static TArray<URACMotionEventNotify*> GetEventNotifies(UAnimSequenceBase* Animation, TArray<float>& TriggerTimes);
};
