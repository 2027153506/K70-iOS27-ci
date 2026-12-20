// 24A446 runtime encoding. Used to *validate* the existing layout before reading.
// Never copy or synthesize field values in the on-device reader.
#pragma once
static const char *const kIos27LimitsEncoding =
    "{?=\"maxFramebufferStorageBits\"I\"linearTextureArrayAlignmentBytes\"I"
    "\"linearTextureArrayAlignmentSlice\"I\"maxTileBuffers\"I\"maxTileTextures\"I"
    "\"maxTileSamplers\"I\"maxTileInlineDataSize\"I\"minTilePixels\"I"
    "\"maxColorAttachments\"I\"maxVertexAttributes\"I\"maxVertexBuffers\"I"
    "\"maxVertexTextures\"I\"maxVertexSamplers\"I\"maxVertexInlineDataSize\"I"
    "\"maxInterpolants\"I\"maxFragmentBuffers\"I\"maxFragmentTextures\"I"
    "\"maxFragmentSamplers\"I\"maxFragmentInlineDataSize\"I\"maxComputeBuffers\"I"
    "\"maxComputeTextures\"I\"maxComputeSamplers\"I\"maxComputeInlineDataSize\"I"
    "\"maxComputeLocalMemorySizes\"I\"maxTotalComputeThreadsPerThreadgroup\"I"
    "\"maxComputeThreadgroupMemory\"I\"maxLineWidth\"f\"maxPointSize\"f"
    "\"maxVisibilityQueryOffset\"I\"padmaxBufferLength\"I"
    "\"minConstantBufferAlignmentBytes\"I\"minBufferNoCopyAlignmentBytes\"I"
    "\"maxTextureWidth1D\"I\"maxTextureWidth2D\"I\"maxTextureHeight2D\"I"
    "\"maxTextureWidth3D\"I\"maxTextureHeight3D\"I\"maxTextureDepth3D\"I"
    "\"maxTextureDimensionCube\"I\"maxTextureLayers\"I\"linearTextureAlignmentBytes\"I"
    "\"iosurfaceTextureAlignmentBytes\"I\"iosurfaceReadOnlyTextureAlignmentBytes\"I"
    "\"deviceLinearTextureAlignmentBytes\"I\"deviceLinearReadOnlyTextureAlignmentBytes\"I"
    "\"maxFunctionConstantIndices\"I\"maxComputeThreadgroupMemoryAlignmentBytes\"I"
    "\"maxInterpolatedComponents\"I\"maxTessellationFactor\"I\"maxIndirectBuffers\"I"
    "\"maxIndirectTextures\"I\"maxIndirectSamplers\"I\"maxIndirectSamplersPerDevice\"I"
    "\"maxFenceInstances\"I\"maxViewportCount\"I\"maxCustomSamplePositions\"I"
    "\"maxVertexAmplificationFactor\"I\"maxVertexAmplificationCount\"I"
    "\"maxTextureBufferWidth\"I\"maxComputeAttributes\"I\"maxIOCommandsInFlight\"I"
    "\"maxPredicatedNestingDepth\"I\"maxAccelerationStructureLevels\"I"
    "\"maxConstantBufferArguments\"I\"maxBufferLength\"Q}";

