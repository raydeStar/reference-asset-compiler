// SPDX-License-Identifier: MIT
#include "RACMotionCharacter.h"

#include "Components/CapsuleComponent.h"
#include "Components/SkeletalMeshComponent.h"
#include "Engine/SkeletalMesh.h"
#include "GameFramework/CharacterMovementComponent.h"
#include "MotionWarpingComponent.h"
#include "RACMotionAnimInstance.h"
#include "RACMotionPerformer.h"

ARACMotionCharacter::ARACMotionCharacter(const FObjectInitializer& ObjectInitializer)
	: Super(ObjectInitializer)
{
	MotionWarping = CreateDefaultSubobject<UMotionWarpingComponent>(TEXT("MotionWarping"));
	Performer = CreateDefaultSubobject<URACMotionPerformer>(TEXT("Performer"));
	AutoPossessAI = EAutoPossessAI::Disabled;
	// The tests own movement without a controller; a game would possess the character.
	GetCharacterMovement()->bRunPhysicsWithNoController = true;
	GetMesh()->VisibilityBasedAnimTickOption = EVisibilityBasedAnimTickOption::AlwaysTickPoseAndRefreshBones;
	GetMesh()->SetRelativeLocation(FVector(0.f, 0.f, -GetCapsuleComponent()->GetUnscaledCapsuleHalfHeight()));
	// Package clips face +Y in component space; the character faces +X.
	GetMesh()->SetRelativeRotation(FRotator(0.f, -90.f, 0.f));
}

void ARACMotionCharacter::UseMesh(USkeletalMesh* Asset)
{
	GetMesh()->SetAnimInstanceClass(URACMotionAnimInstance::StaticClass());
	GetMesh()->SetSkeletalMeshAsset(Asset);
	GetMesh()->InitAnim(true);
}
