// SPDX-License-Identifier: MIT
#pragma once

#include "CoreMinimal.h"
#include "RACMotionTypes.generated.h"

/** The kinds framewright.motion-package/1 declares for an event. */
UENUM(BlueprintType)
enum class ERACMotionEventKind : uint8
{
	Gameplay,
	Audio,
	Fx,
	ContactOpen,
	ContactClose
};

/** Who owns the actor's movement while the clip plays. */
UENUM(BlueprintType)
enum class ERACRootMotionPolicy : uint8
{
	/** The controller moves the capsule; the clip's root does not travel. */
	InPlace,
	/** The clip's root travel is handed to the movement component, once. */
	RootDriven
};

/** One held contact: opens on a contact_open event, closes on a contact_close event. */
USTRUCT(BlueprintType)
struct RACMOTIONRUNTIME_API FRACMotionContact
{
	GENERATED_BODY()

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	FName Effector;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	FName AnchorId;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	FName OpensEvent;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	FName ClosesEvent;

	/** Upper, lower and end bone of the effector's limb, in engine bone names. */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	TArray<FName> Chain;

	/** The contact point in the end bone, as the compiler's contact solve used it (centimetres). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	FVector EffectorOffsetCm = FVector::ZeroVector;

	/** Where the clip was authored to meet the anchor, in component space (centimetres). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	FVector AnchorCm = FVector::ZeroVector;

	/** The clip curve that weights the contact solve (0 free, 1 held). */
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	FName WeightCurve;
};
