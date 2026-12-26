"""LIVE-SOURCE-01 L0: ctypes layout of LMU's shared memory block `LMU_Data` (read-only use).

Transcribed field by field from the Studio 397 SDK headers installed with LMU
(Support/SharedMemoryInterface; the headers themselves are not redistributed). Pinned by HEADER_SHA256:
a game update that changes the headers makes the source INCOMPATIBLE until this file is reviewed.

ABI: Windows x64. InternalsPlugin.hpp wraps its structs in #pragma pack(push, 4) and pops it at the end, so
the V01 structs use pack 4 (_S4) while the SharedMemoryInterface.hpp containers use native alignment (_N).
Expected sizes are the ones calculated on 03/11 (the original SDK layout notes): not compiled, still calculated.
"""
from __future__ import annotations

from ctypes import (Structure, c_bool, c_char, c_double, c_float, c_int8, c_int16, c_int32, c_uint8,
                    c_uint16, c_uint32, c_uint64, c_void_p, sizeof)

HEADER_SHA256 = {
    'InternalsPlugin.hpp': '9b6ee8cf610fa5049b18df580a9a9bc9ebb91346fc466584d576a6442abcf68f',
    'SharedMemoryInterface.hpp': 'a82833d5e9e277a7c3af8802518e35ea62f4ec7c7c7c9083650282e4edf1f8bf',
    'PluginObjects.hpp': 'f65f1d2226af1acb277f8337fb10d8955db384118fc36eef95ea446be058e247',
}
MAX_VEHICLES = 104
SME_MAX = 16
SME_UPDATE_SCORING, SME_UPDATE_TELEMETRY = 10, 11
MAX_PATH = 260


class _S4(Structure):
    _pack_ = 4


class TelemVect3(_S4):
    _fields_ = [('x', c_double), ('y', c_double), ('z', c_double)]


class TelemWheel(_S4):
    _fields_ = [
        ('mSuspensionDeflection', c_double),
        ('mRideHeight', c_double),
        ('mSuspForce', c_double),
        ('mBrakeTemp', c_double),
        ('mBrakePressure', c_double),
        ('mRotation', c_double),
        ('mLateralPatchVel', c_double),
        ('mLongitudinalPatchVel', c_double),
        ('mLateralGroundVel', c_double),
        ('mLongitudinalGroundVel', c_double),
        ('mCamber', c_double),
        ('mLateralForce', c_double),
        ('mLongitudinalForce', c_double),
        ('mTireLoad', c_double),
        ('mGripFract', c_double),
        ('mPressure', c_double),
        ('mTemperature', c_double * 3),
        ('mWear', c_double),
        ('mTerrainName', c_char * 16),
        ('mSurfaceType', c_uint8),
        ('mFlat', c_bool),
        ('mDetached', c_bool),
        ('mStaticUndeflectedRadius', c_uint8),
        ('mVerticalTireDeflection', c_double),
        ('mWheelYLocation', c_double),
        ('mToe', c_double),
        ('mTireCarcassTemperature', c_double),
        ('mTireInnerLayerTemperature', c_double * 3),
        ('mOptimalTemp', c_float),
        ('mCompoundIndex', c_uint8),
        ('mCompoundType', c_uint8),
        ('mExpansion', c_uint8 * 18),
    ]

class TelemInfo(_S4):
    _fields_ = [
        ('mID', c_int32),
        ('mDeltaTime', c_double),
        ('mElapsedTime', c_double),
        ('mLapNumber', c_int32),
        ('mLapStartET', c_double),
        ('mVehicleName', c_char * 64),
        ('mTrackName', c_char * 64),
        ('mPos', TelemVect3),
        ('mLocalVel', TelemVect3),
        ('mLocalAccel', TelemVect3),
        ('mOri', TelemVect3 * 3),
        ('mLocalRot', TelemVect3),
        ('mLocalRotAccel', TelemVect3),
        ('mGear', c_int32),
        ('mEngineRPM', c_double),
        ('mEngineWaterTemp', c_double),
        ('mEngineOilTemp', c_double),
        ('mClutchRPM', c_double),
        ('mUnfilteredThrottle', c_double),
        ('mUnfilteredBrake', c_double),
        ('mUnfilteredSteering', c_double),
        ('mUnfilteredClutch', c_double),
        ('mFilteredThrottle', c_double),
        ('mFilteredBrake', c_double),
        ('mFilteredSteering', c_double),
        ('mFilteredClutch', c_double),
        ('mSteeringShaftTorque', c_double),
        ('mFront3rdDeflection', c_double),
        ('mRear3rdDeflection', c_double),
        ('mFrontWingHeight', c_double),
        ('mFrontRideHeight', c_double),
        ('mRearRideHeight', c_double),
        ('mDrag', c_double),
        ('mFrontDownforce', c_double),
        ('mRearDownforce', c_double),
        ('mFuel', c_double),
        ('mEngineMaxRPM', c_double),
        ('mScheduledStops', c_uint8),
        ('mOverheating', c_bool),
        ('mDetached', c_bool),
        ('mHeadlights', c_bool),
        ('mDentSeverity', c_uint8 * 8),
        ('mLastImpactET', c_double),
        ('mLastImpactMagnitude', c_double),
        ('mLastImpactPos', TelemVect3),
        ('mEngineTorque', c_double),
        ('mCurrentSector', c_int32),
        ('mSpeedLimiter', c_uint8),
        ('mMaxGears', c_uint8),
        ('mFrontTireCompoundIndex', c_uint8),
        ('mRearTireCompoundIndex', c_uint8),
        ('mFuelCapacity', c_double),
        ('mFrontFlapActivated', c_uint8),
        ('mRearFlapActivated', c_uint8),
        ('mRearFlapLegalStatus', c_uint8),
        ('mIgnitionStarter', c_uint8),
        ('mFrontTireCompoundName', c_char * 18),
        ('mRearTireCompoundName', c_char * 18),
        ('mSpeedLimiterAvailable', c_uint8),
        ('mAntiStallActivated', c_uint8),
        ('mUnused', c_uint8 * 2),
        ('mVisualSteeringWheelRange', c_float),
        ('mRearBrakeBias', c_double),
        ('mTurboBoostPressure', c_double),
        ('mPhysicsToGraphicsOffset', c_float * 3),
        ('mPhysicalSteeringWheelRange', c_float),
        ('mDeltaBest', c_double),
        ('mBatteryChargeFraction', c_double),
        ('mElectricBoostMotorTorque', c_double),
        ('mElectricBoostMotorRPM', c_double),
        ('mElectricBoostMotorTemperature', c_double),
        ('mElectricBoostWaterTemperature', c_double),
        ('mElectricBoostMotorState', c_uint8),
        ('mLapInvalidated', c_bool),
        ('mABSActive', c_bool),
        ('mTCActive', c_bool),
        ('mSpeedLimiterActive', c_bool),
        ('mWiperState', c_uint8),
        ('mTC', c_uint8),
        ('mTCMax', c_uint8),
        ('mTCSlip', c_uint8),
        ('mTCSlipMax', c_uint8),
        ('mTCCut', c_uint8),
        ('mTCCutMax', c_uint8),
        ('mABS', c_uint8),
        ('mABSMax', c_uint8),
        ('mMotorMap', c_uint8),
        ('mMotorMapMax', c_uint8),
        ('mMigration', c_uint8),
        ('mMigrationMax', c_uint8),
        ('mFrontAntiSway', c_uint8),
        ('mFrontAntiSwayMax', c_uint8),
        ('mRearAntiSway', c_uint8),
        ('mRearAntiSwayMax', c_uint8),
        ('mLiftAndCoastProgress', c_uint8),
        ('mTrackLimitsSteps', c_uint8),
        ('mRegen', c_float),
        ('mSoC', c_float),
        ('mVirtualEnergy', c_float),
        ('mTimeGapCarAhead', c_float),
        ('mTimeGapCarBehind', c_float),
        ('mTimeGapPlaceAhead', c_float),
        ('mTimeGapPlaceBehind', c_float),
        ('mVehicleModel', c_char * 30),
        ('mVehicleClass', c_uint8),
        ('mVehicleChampionship', c_uint8),
        ('mExpansion', c_uint8 * 20),
        ('mWheel', TelemWheel * 4),
    ]

class VehicleScoringInfo(_S4):
    _fields_ = [
        ('mID', c_int32),
        ('mDriverName', c_char * 32),
        ('mVehicleName', c_char * 64),
        ('mTotalLaps', c_int16),
        ('mSector', c_int8),
        ('mFinishStatus', c_int8),
        ('mLapDist', c_double),
        ('mPathLateral', c_double),
        ('mTrackEdge', c_double),
        ('mBestSector1', c_double),
        ('mBestSector2', c_double),
        ('mBestLapTime', c_double),
        ('mLastSector1', c_double),
        ('mLastSector2', c_double),
        ('mLastLapTime', c_double),
        ('mCurSector1', c_double),
        ('mCurSector2', c_double),
        ('mNumPitstops', c_int16),
        ('mNumPenalties', c_int16),
        ('mIsPlayer', c_bool),
        ('mControl', c_int8),
        ('mInPits', c_bool),
        ('mPlace', c_uint8),
        ('mVehicleClass', c_char * 32),
        ('mTimeBehindNext', c_double),
        ('mLapsBehindNext', c_int32),
        ('mTimeBehindLeader', c_double),
        ('mLapsBehindLeader', c_int32),
        ('mLapStartET', c_double),
        ('mPos', TelemVect3),
        ('mLocalVel', TelemVect3),
        ('mLocalAccel', TelemVect3),
        ('mOri', TelemVect3 * 3),
        ('mLocalRot', TelemVect3),
        ('mLocalRotAccel', TelemVect3),
        ('mHeadlights', c_uint8),
        ('mPitState', c_uint8),
        ('mServerScored', c_uint8),
        ('mIndividualPhase', c_uint8),
        ('mQualification', c_int32),
        ('mTimeIntoLap', c_double),
        ('mEstimatedLapTime', c_double),
        ('mPitGroup', c_char * 24),
        ('mFlag', c_uint8),
        ('mUnderYellow', c_bool),
        ('mCountLapFlag', c_uint8),
        ('mInGarageStall', c_bool),
        ('mUpgradePack', c_uint8 * 16),
        ('mPitLapDist', c_float),
        ('mBestLapSector1', c_float),
        ('mBestLapSector2', c_float),
        ('mSteamID', c_uint64),
        ('mVehFilename', c_char * 32),
        ('mAttackMode', c_int16),
        ('mFuelFraction', c_uint8),
        ('mDRSState', c_bool),
        ('mExpansion', c_uint8 * 4),
    ]

class ScoringInfo(_S4):
    _fields_ = [
        ('mTrackName', c_char * 64),
        ('mSession', c_int32),
        ('mCurrentET', c_double),
        ('mEndET', c_double),
        ('mMaxLaps', c_int32),
        ('mLapDist', c_double),
        ('mResultsStream', c_void_p),
        ('mNumVehicles', c_int32),
        ('mGamePhase', c_uint8),
        ('mYellowFlagState', c_int8),
        ('mSectorFlag', c_int8 * 3),
        ('mStartLight', c_uint8),
        ('mNumRedLights', c_uint8),
        ('mInRealtime', c_bool),
        ('mPlayerName', c_char * 32),
        ('mPlrFileName', c_char * 64),
        ('mDarkCloud', c_double),
        ('mRaining', c_double),
        ('mAmbientTemp', c_double),
        ('mTrackTemp', c_double),
        ('mWind', TelemVect3),
        ('mMinPathWetness', c_double),
        ('mMaxPathWetness', c_double),
        ('mGameMode', c_uint8),
        ('mIsPasswordProtected', c_bool),
        ('mServerPort', c_uint16),
        ('mServerPublicIP', c_uint32),
        ('mMaxPlayers', c_int32),
        ('mServerName', c_char * 32),
        ('mStartET', c_float),
        ('mAvgPathWetness', c_double),
        ('mSessionTimeRemaining', c_float),
        ('mTimeOfDay', c_float),
        ('mIsFixedSetup', c_bool),
        ('mTrackGripLevel', c_uint8),
        ('mCloudCoverage', c_uint8),
        ('mTrackLimitsStepsPerPenalty', c_uint8),
        ('mTrackLimitsStepsPerPoint', c_uint8),
        ('mExpansion', c_uint8 * 187),
        ('mVehicle', c_void_p),
    ]

class ApplicationState(_S4):
    _fields_ = [
        ('mAppWindow', c_void_p),
        ('mWidth', c_uint32),
        ('mHeight', c_uint32),
        ('mRefreshRate', c_uint32),
        ('mWindowed', c_uint32),
        ('mOptionsLocation', c_uint8),
        ('mOptionsPage', c_char * 31),
        ('mExpansion', c_uint8 * 204),
    ]

class _N(Structure):
    pass


class SharedMemoryGeneric(_N):
    _fields_ = [('events', c_uint32 * SME_MAX), ('gameVersion', c_int32), ('FFBTorque', c_float),
                ('appInfo', ApplicationState)]


class SharedMemoryPathData(_N):
    _fields_ = [(name, c_char * MAX_PATH) for name in
                ('userData', 'customVariables', 'stewardResults', 'playerProfile', 'pluginsFolder')]


class SharedMemoryScoringData(_N):
    _fields_ = [('scoringInfo', ScoringInfo), ('scoringStreamSize', c_uint64),
                ('vehScoringInfo', VehicleScoringInfo * MAX_VEHICLES), ('scoringStream', c_char * 65536)]


class SharedMemoryTelemetryData(_N):
    _fields_ = [('activeVehicles', c_uint8), ('playerVehicleIdx', c_uint8), ('playerHasVehicle', c_bool),
                ('telemInfo', TelemInfo * MAX_VEHICLES)]


class SharedMemoryObjectOut(_N):
    _fields_ = [('generic', SharedMemoryGeneric), ('paths', SharedMemoryPathData),
                ('scoring', SharedMemoryScoringData), ('telemetry', SharedMemoryTelemetryData)]


class SharedMemoryLayout(_N):
    _fields_ = [('data', SharedMemoryObjectOut)]


LAYOUT_SIZE = sizeof(SharedMemoryLayout)
