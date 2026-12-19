// SPDX-License-Identifier: MIT
#include "RACMotionScripting.h"

#include "Animation/AnimSequenceBase.h"
#include "Animation/Skeleton.h"
#include "RACMotionClipData.h"
#include "RACMotionEventNotify.h"

void URACMotionScripting::GetReferenceSkeleton(const USkeleton* Skeleton, TArray<FName>& Names, TArray<int32>& Parents, TArray<FTransform>& LocalRest)
{
	Names.Reset();
	Parents.Reset();
	LocalRest.Reset();
	if (!Skeleton)
	{
		return;
	}
	const FReferenceSkeleton& Reference = Skeleton->GetReferenceSkeleton();
	for (int32 Index = 0; Index < Reference.GetRawBoneNum(); ++Index)
	{
		Names.Add(Reference.GetBoneName(Index));
		Parents.Add(Reference.GetParentIndex(Index));
		LocalRest.Add(Reference.GetRefBonePose()[Index]);
	}
}

bool URACMotionScripting::SetClipData(UAnimationAsset* Asset, URACMotionClipData* Data)
{
	if (!Asset || !Data)
	{
		return false;
	}
	Asset->Modify();
	Asset->RemoveUserDataOfClass(URACMotionClipData::StaticClass());
	Asset->AddAssetUserData(Data);
	return Asset->GetAssetUserData<URACMotionClipData>() == Data;
}

URACMotionClipData* URACMotionScripting::GetClipData(UAnimationAsset* Asset)
{
	return Asset ? Asset->GetAssetUserData<URACMotionClipData>() : nullptr;
}

TArray<URACMotionEventNotify*> URACMotionScripting::GetEventNotifies(UAnimSequenceBase* Animation, TArray<float>& TriggerTimes)
{
	TArray<URACMotionEventNotify*> Out;
	TriggerTimes.Reset();
	if (!Animation)
	{
		return Out;
	}
	for (const FAnimNotifyEvent& Event : Animation->Notifies)
	{
		if (URACMotionEventNotify* Notify = Cast<URACMotionEventNotify>(Event.Notify))
		{
			Out.Add(Notify);
			TriggerTimes.Add(Event.GetTriggerTime());
		}
	}
	return Out;
}
