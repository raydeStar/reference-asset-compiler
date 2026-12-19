// SPDX-License-Identifier: MIT
using UnrealBuildTool;

public class RACMotionRuntime : ModuleRules
{
	public RACMotionRuntime(ReadOnlyTargetRules Target) : base(Target)
	{
		PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
		PublicDependencyModuleNames.AddRange(new[] { "Core", "CoreUObject", "Engine", "AnimationCore", "MotionWarping" });
	}
}
