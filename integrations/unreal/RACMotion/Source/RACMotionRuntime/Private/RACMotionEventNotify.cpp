// SPDX-License-Identifier: MIT
#include "RACMotionEventNotify.h"

FString URACMotionEventNotify::GetNotifyName_Implementation() const
{
	return FString::Printf(TEXT("RAC %s at %lld/%lld s"), *EventName.ToString(), TimeNumerator, TimeDenominator);
}

void URACMotionEventNotify::Notify(USkeletalMeshComponent* MeshComp, UAnimSequenceBase* Animation, const FAnimNotifyEventReference& EventReference)
{
	Super::Notify(MeshComp, Animation, EventReference);
	if (Observer())
	{
		Observer()(*this, MeshComp);
	}
}

TFunction<void(const URACMotionEventNotify&, USkeletalMeshComponent*)>& URACMotionEventNotify::Observer()
{
	static TFunction<void(const URACMotionEventNotify&, USkeletalMeshComponent*)> Instance;
	return Instance;
}
