// SPDX-License-Identifier: MIT
#pragma once

#include "CoreMinimal.h"
#include "Engine/AssetUserData.h"
#include "RACMotionTypes.h"
#include "RACMotionClipData.generated.h"

/** What the package said about a clip, kept on the imported animation. */
UCLASS(BlueprintType)
class RACMOTIONRUNTIME_API URACMotionClipData : public UAssetUserData
{
	GENERATED_BODY()

public:
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	FString PackageId;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	FString ClipId;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	FName ClipName;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	int32 Revision = 0;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	FString ContentSha256;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	int32 FpsNumerator = 0;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	int32 FpsDenominator = 1;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	int32 Frames = 0;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	ERACRootMotionPolicy RootMotion = ERACRootMotionPolicy::InPlace;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	FVector RootTravelCm = FVector::ZeroVector;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	TArray<FRACMotionContact> Contacts;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	TArray<FName> Curves;
};
