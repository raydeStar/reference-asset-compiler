// SPDX-License-Identifier: MIT
using UnrealBuildTool;

public class RACMotionPlaytest : ModuleRules
{
	public RACMotionPlaytest(ReadOnlyTargetRules Target) : base(Target)
	{
		PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;
		PublicDependencyModuleNames.AddRange(new[] { "Core", "CoreUObject", "Engine", "RACMotionRuntime" });
		PrivateDependencyModuleNames.AddRange(new[] { "InputCore", "Json", "RenderCore", "RHI" });
	}
}
