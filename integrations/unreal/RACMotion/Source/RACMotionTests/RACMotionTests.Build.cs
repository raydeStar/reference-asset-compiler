// SPDX-License-Identifier: MIT
using UnrealBuildTool;

public class RACMotionTests : ModuleRules
{
	public RACMotionTests(ReadOnlyTargetRules Target) : base(Target)
	{
		PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
		PrivateDependencyModuleNames.AddRange(new[] { "Core", "CoreUObject", "Engine", "Json", "MotionWarping", "RACMotionRuntime" });
	}
}
