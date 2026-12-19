// SPDX-License-Identifier: MIT
#pragma once

#include "CoreMinimal.h"
#include "RACMotionTypes.h"

class UAnimSequenceBase;

struct FRACScheduledEvent
{
	FName Name;
	ERACMotionEventKind Kind = ERACMotionEventKind::Gameplay;
	int64 TimeNumerator = 0;
	int64 TimeDenominator = 1;
	int64 Tick = 0;
};

/**
 * The firing rule of framewright.motion-package/1 (src/reference_asset_compiler/motion_package.py):
 * a playback that starts on tick S is at (K - S) / Hz seconds on tick K, and an event at the
 * exact time N / D seconds fires on S + ceil(N * Hz / D). Integer arithmetic only, so an event
 * that falls exactly on a tick fires on that tick and never the next.
 */
struct RACMOTIONRUNTIME_API FRACMotionFiringRule
{
	static int64 FireTick(int64 Numerator, int64 Denominator, int32 TickHz, int64 StartTick);

	/** Every RAC Motion Event on the animation, scheduled for a playback starting on StartTick. */
	static TArray<FRACScheduledEvent> Schedule(const UAnimSequenceBase* Animation, int32 TickHz, int64 StartTick);
};
