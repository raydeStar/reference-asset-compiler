// SPDX-License-Identifier: MIT
#pragma once

#include "CoreMinimal.h"
#include "GameFramework/Character.h"
#include "RACMotionCharacter.generated.h"

class UMotionWarpingComponent;
class URACMotionPerformer;
class USkeletalMesh;

/** A character for package clips: capsule movement, motion warping and a performer. */
UCLASS()
class RACMOTIONRUNTIME_API ARACMotionCharacter : public ACharacter
{
	GENERATED_BODY()

public:
	ARACMotionCharacter(const FObjectInitializer& ObjectInitializer);

	/** Gives the character its mesh and the package anim instance; the mesh faces +X. */
	void UseMesh(USkeletalMesh* Asset);

	UPROPERTY(VisibleAnywhere, Category = "RAC Motion")
	TObjectPtr<UMotionWarpingComponent> MotionWarping;

	UPROPERTY(VisibleAnywhere, Category = "RAC Motion")
	TObjectPtr<URACMotionPerformer> Performer;
};
