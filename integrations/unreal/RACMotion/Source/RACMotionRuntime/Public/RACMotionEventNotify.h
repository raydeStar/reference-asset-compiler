// SPDX-License-Identifier: MIT
#pragma once

#include "CoreMinimal.h"
#include "Animation/AnimNotifies/AnimNotify.h"
#include "RACMotionTypes.h"
#include "RACMotionEventNotify.generated.h"

/**
 * A package event with its exact time. The engine stores a notify's trigger time as
 * a float; this keeps the rational time the package declared (TimeNumerator /
 * TimeDenominator seconds), so a dispatcher can fire it on the exact tick instead of
 * whichever tick the float lands on. The engine still calls Notify when its own
 * float crossing happens; that call is reported to Observer as evidence only.
 */
UCLASS(meta = (DisplayName = "RAC Motion Event"))
class RACMOTIONRUNTIME_API URACMotionEventNotify : public UAnimNotify
{
	GENERATED_BODY()

public:
	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	FName EventName;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	ERACMotionEventKind Kind = ERACMotionEventKind::Gameplay;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	int64 TimeNumerator = 0;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	int64 TimeDenominator = 1;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	FString ClipId;

	UPROPERTY(EditAnywhere, BlueprintReadWrite, Category = "RAC Motion")
	int32 Revision = 0;

	virtual FString GetNotifyName_Implementation() const override;
	virtual void Notify(USkeletalMeshComponent* MeshComp, UAnimSequenceBase* Animation, const FAnimNotifyEventReference& EventReference) override;

	/** Called on every engine-native firing; empty unless a test is watching. */
	static TFunction<void(const URACMotionEventNotify&, USkeletalMeshComponent*)>& Observer();
};
