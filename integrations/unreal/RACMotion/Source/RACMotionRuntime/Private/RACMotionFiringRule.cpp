// SPDX-License-Identifier: MIT
#include "RACMotionFiringRule.h"

#include "Animation/AnimSequenceBase.h"
#include "RACMotionEventNotify.h"

int64 FRACMotionFiringRule::FireTick(int64 Numerator, int64 Denominator, int32 TickHz, int64 StartTick)
{
	check(Numerator >= 0 && Denominator > 0 && TickHz > 0);
	const int64 Scaled = Numerator * TickHz;
	return StartTick + (Scaled + Denominator - 1) / Denominator;
}

TArray<FRACScheduledEvent> FRACMotionFiringRule::Schedule(const UAnimSequenceBase* Animation, int32 TickHz, int64 StartTick)
{
	TArray<FRACScheduledEvent> Out;
	if (!Animation)
	{
		return Out;
	}
	for (const FAnimNotifyEvent& Event : Animation->Notifies)
	{
		if (const URACMotionEventNotify* Notify = Cast<URACMotionEventNotify>(Event.Notify))
		{
			if (Notify->TimeDenominator <= 0 || Notify->TimeNumerator < 0)
			{
				continue;
			}
			FRACScheduledEvent& Item = Out.AddDefaulted_GetRef();
			Item.Name = Notify->EventName;
			Item.Kind = Notify->Kind;
			Item.TimeNumerator = Notify->TimeNumerator;
			Item.TimeDenominator = Notify->TimeDenominator;
			Item.Tick = FireTick(Notify->TimeNumerator, Notify->TimeDenominator, TickHz, StartTick);
		}
	}
	Out.Sort([](const FRACScheduledEvent& A, const FRACScheduledEvent& B)
	{
		return A.Tick != B.Tick ? A.Tick < B.Tick : A.Name.LexicalLess(B.Name);
	});
	return Out;
}
