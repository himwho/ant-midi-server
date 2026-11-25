//
//  UVCCameraControl.h
//  desktop-controller
//
//  Direct UVC (USB Video Class) control requests for a webcam, used for
//  settings AVFoundation does not expose on macOS — notably manual focus
//  distance. Requests go over the USB default control pipe via IOKit, so they
//  work while AVFoundation is streaming from the same camera.
//

#pragma once

#include <memory>
#include <string>

class UVCCameraControl {
public:
    UVCCameraControl();
    ~UVCCameraControl();
    UVCCameraControl(const UVCCameraControl&) = delete;
    UVCCameraControl& operator=(const UVCCameraControl&) = delete;

    // Attach to the USB device behind the camera at `ofDeviceIndex`, using
    // the same device ordering as ofVideoGrabber::listDevices() on macOS.
    // Returns false for non-USB cameras (built-in, virtual, Continuity).
    bool open(int ofDeviceIndex);
    bool isOpen() const;

    // true once open() found a camera that answers the focus controls
    bool supportsFocus() const { return bFocusSupported; }
    int focusMin() const { return mFocusMin; }
    int focusMax() const { return mFocusMax; }
    int focusStep() const { return mFocusStep; }

    bool getAutoFocus(bool& enabled);
    bool setAutoFocus(bool enabled);
    bool getFocus(int& value);
    bool setFocus(int value); // clamped and snapped to the camera's step

private:
    struct Impl;
    std::unique_ptr<Impl> impl;
    bool bFocusSupported = false;
    int mFocusMin = 0, mFocusMax = 0, mFocusStep = 1;
};
