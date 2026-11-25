//
//  UVCCameraControl.mm
//  desktop-controller
//

#include "UVCCameraControl.h"
#include "ofLog.h"

#import <AVFoundation/AVFoundation.h>
#include <IOKit/IOKitLib.h>
#include <IOKit/IOCFPlugIn.h>
#include <IOKit/usb/IOUSBLib.h>
#include <algorithm>
#include <cmath>

namespace {
    // UVC 1.1 request codes
    constexpr uint8_t SET_CUR = 0x01;
    constexpr uint8_t GET_CUR = 0x81;
    constexpr uint8_t GET_MIN = 0x82;
    constexpr uint8_t GET_MAX = 0x83;
    constexpr uint8_t GET_RES = 0x84;
    // Camera Terminal control selectors
    constexpr uint8_t CT_FOCUS_ABSOLUTE_CONTROL = 0x06;
    constexpr uint8_t CT_FOCUS_AUTO_CONTROL = 0x08;
    // bmRequestType: class request addressed to an interface
    constexpr uint8_t REQ_TYPE_SET = 0x21; // host-to-device
    constexpr uint8_t REQ_TYPE_GET = 0xA1; // device-to-host

    // Same device list and order as ofAVFoundationGrabber::listDevices()
    // (openFrameworks 0.12.1), so an ofVideoGrabber device id maps to the
    // same AVCaptureDevice.
    AVCaptureDevice* avDeviceForOfIndex(int index) {
        NSMutableArray* deviceTypes = [NSMutableArray arrayWithObject:AVCaptureDeviceTypeBuiltInWideAngleCamera];
        if (@available(macOS 14.0, *)) {
            [deviceTypes addObject:AVCaptureDeviceTypeExternal];
            [deviceTypes addObject:AVCaptureDeviceTypeContinuityCamera];
        }
        AVCaptureDeviceDiscoverySession* session = [AVCaptureDeviceDiscoverySession
            discoverySessionWithDeviceTypes:deviceTypes
            mediaType:AVMediaTypeVideo
            position:AVCaptureDevicePositionUnspecified];
        NSArray* devices = [session devices];
        if ([devices count] > 1) {
            devices = [devices sortedArrayUsingComparator:^NSComparisonResult(AVCaptureDevice* d1, AVCaptureDevice* d2) {
                BOOL ft1 = [d1.localizedName hasPrefix:@"FaceTime"];
                BOOL ft2 = [d2.localizedName hasPrefix:@"FaceTime"];
                if (ft1 && !ft2) return NSOrderedAscending;
                if (!ft1 && ft2) return NSOrderedDescending;
                return [d1.localizedName compare:d2.localizedName];
            }];
        }
        if (index < 0 || index >= (int)[devices count]) return nil;
        return devices[index];
    }
}

struct UVCCameraControl::Impl {
    IOUSBDeviceInterface** dev = nullptr;
    uint8_t vcInterface = 0;   // VideoControl interface number
    uint8_t cameraTerminal = 0; // Camera Terminal (input terminal) id

    ~Impl() {
        if (dev) (*dev)->Release(dev);
    }

    IOReturn request(uint8_t type, uint8_t req, uint8_t selector, void* data, uint16_t len) {
        if (!dev) return kIOReturnNotOpen;
        IOUSBDevRequest r;
        r.bmRequestType = type;
        r.bRequest = req;
        r.wValue = (uint16_t)selector << 8;
        r.wIndex = ((uint16_t)cameraTerminal << 8) | vcInterface;
        r.wLength = len;
        r.pData = data;
        r.wLenDone = 0;
        return (*dev)->DeviceRequest(dev, &r);
    }

    // Walk the configuration descriptor for the VideoControl interface
    // (class 0x0E, subclass 0x01) and its Camera Terminal (input terminal of
    // type ITT_CAMERA 0x0201).
    bool parseDescriptors() {
        IOUSBConfigurationDescriptorPtr cd = nullptr;
        if ((*dev)->GetConfigurationDescriptorPtr(dev, 0, &cd) != kIOReturnSuccess || !cd) return false;
        const uint8_t* p = (const uint8_t*)cd;
        int total = USBToHostWord(cd->wTotalLength);
        int curInterface = -1, curClass = 0, curSubclass = 0;
        int vcIf = -1, ct = -1;
        for (int i = 0; i + 2 <= total && p[i] >= 2; i += p[i]) {
            uint8_t len = p[i], type = p[i + 1];
            if (i + len > total) break;
            if (type == 0x04 && len >= 9) { // interface descriptor
                curInterface = p[i + 2];
                curClass = p[i + 5];
                curSubclass = p[i + 6];
            } else if (type == 0x24 && curClass == 0x0E && curSubclass == 0x01) { // CS_INTERFACE in VC
                if (vcIf < 0) vcIf = curInterface;
                if (len >= 8 && p[i + 2] == 0x02) { // VC_INPUT_TERMINAL
                    uint16_t termType = p[i + 4] | (p[i + 5] << 8);
                    if (termType == 0x0201 && ct < 0) ct = p[i + 3];
                }
            }
        }
        if (vcIf < 0 || ct < 0) return false;
        vcInterface = (uint8_t)vcIf;
        cameraTerminal = (uint8_t)ct;
        return true;
    }
};

UVCCameraControl::UVCCameraControl() {}
UVCCameraControl::~UVCCameraControl() {}

bool UVCCameraControl::isOpen() const { return impl && impl->dev; }

bool UVCCameraControl::open(int ofDeviceIndex) {
    impl.reset();
    bFocusSupported = false;

    uint32_t locationID = 0;
    uint16_t vendorID = 0, productID = 0;
    std::string name;
    @autoreleasepool {
        AVCaptureDevice* avDevice = avDeviceForOfIndex(ofDeviceIndex);
        if (!avDevice) return false;
        name = [avDevice.localizedName UTF8String];
        // USB cameras have a uniqueID of the form 0x<locationID:8><vid:4><pid:4>
        NSString* uid = avDevice.uniqueID;
        if (![uid hasPrefix:@"0x"] || uid.length < 11) return false;
        unsigned long long v = strtoull([uid UTF8String], nullptr, 16);
        locationID = (uint32_t)(v >> 32);
        vendorID = (uint16_t)((v >> 16) & 0xFFFF);
        productID = (uint16_t)(v & 0xFFFF);
    }
    if (locationID == 0) return false;

    io_iterator_t iter = 0;
    if (IOServiceGetMatchingServices(kIOMainPortDefault, IOServiceMatching(kIOUSBDeviceClassName), &iter) != KERN_SUCCESS) {
        return false;
    }
    io_service_t service;
    io_service_t match = 0;
    while ((service = IOIteratorNext(iter))) {
        uint32_t loc = 0;
        CFTypeRef locRef = IORegistryEntryCreateCFProperty(service, CFSTR(kUSBDevicePropertyLocationID), kCFAllocatorDefault, 0);
        if (locRef) {
            CFNumberGetValue((CFNumberRef)locRef, kCFNumberSInt32Type, &loc);
            CFRelease(locRef);
        }
        if (loc == locationID && !match) {
            match = service;
        } else {
            IOObjectRelease(service);
        }
    }
    IOObjectRelease(iter);
    if (!match) {
        ofLogWarning("UVCCameraControl") << "No USB device at location 0x" << std::hex << locationID
                                         << " for camera " << std::dec << ofDeviceIndex << " (" << name << ")";
        return false;
    }

    IOCFPlugInInterface** plugin = nullptr;
    SInt32 score = 0;
    kern_return_t kr = IOCreatePlugInInterfaceForService(match, kIOUSBDeviceUserClientTypeID,
                                                         kIOCFPlugInInterfaceID, &plugin, &score);
    IOObjectRelease(match);
    if (kr != KERN_SUCCESS || !plugin) return false;

    auto newImpl = std::make_unique<Impl>();
    HRESULT hr = (*plugin)->QueryInterface(plugin, CFUUIDGetUUIDBytes(kIOUSBDeviceInterfaceID),
                                           (LPVOID*)&newImpl->dev);
    IODestroyPlugInInterface(plugin);
    if (hr != S_OK || !newImpl->dev) {
        newImpl->dev = nullptr;
        return false;
    }
    if (!newImpl->parseDescriptors()) {
        ofLogNotice("UVCCameraControl") << "Camera " << ofDeviceIndex << " (" << name << ") has no UVC camera terminal";
        return false;
    }
    impl = std::move(newImpl);

    // probe focus support and range
    uint16_t minV = 0, maxV = 0, res = 0;
    if (impl->request(REQ_TYPE_GET, GET_MIN, CT_FOCUS_ABSOLUTE_CONTROL, &minV, 2) == kIOReturnSuccess &&
        impl->request(REQ_TYPE_GET, GET_MAX, CT_FOCUS_ABSOLUTE_CONTROL, &maxV, 2) == kIOReturnSuccess &&
        USBToHostWord(maxV) > USBToHostWord(minV)) {
        mFocusMin = USBToHostWord(minV);
        mFocusMax = USBToHostWord(maxV);
        mFocusStep = 1;
        if (impl->request(REQ_TYPE_GET, GET_RES, CT_FOCUS_ABSOLUTE_CONTROL, &res, 2) == kIOReturnSuccess &&
            USBToHostWord(res) > 0) {
            mFocusStep = USBToHostWord(res);
        }
        bFocusSupported = true;
    }
    ofLogNotice("UVCCameraControl") << "Camera " << ofDeviceIndex << " (" << name << ") "
                                    << std::hex << vendorID << ":" << productID << std::dec
                                    << (bFocusSupported
                                        ? " focus " + std::to_string(mFocusMin) + "-" + std::to_string(mFocusMax) +
                                          " step " + std::to_string(mFocusStep)
                                        : std::string(" has no focus control"));
    return true;
}

bool UVCCameraControl::getAutoFocus(bool& enabled) {
    if (!isOpen()) return false;
    uint8_t v = 0;
    if (impl->request(REQ_TYPE_GET, GET_CUR, CT_FOCUS_AUTO_CONTROL, &v, 1) != kIOReturnSuccess) return false;
    enabled = v != 0;
    return true;
}

bool UVCCameraControl::setAutoFocus(bool enabled) {
    if (!isOpen()) return false;
    uint8_t v = enabled ? 1 : 0;
    IOReturn r = impl->request(REQ_TYPE_SET, SET_CUR, CT_FOCUS_AUTO_CONTROL, &v, 1);
    if (r != kIOReturnSuccess) {
        ofLogWarning("UVCCameraControl") << "setAutoFocus failed: 0x" << std::hex << r;
    }
    return r == kIOReturnSuccess;
}

bool UVCCameraControl::getFocus(int& value) {
    if (!isOpen()) return false;
    uint16_t v = 0;
    if (impl->request(REQ_TYPE_GET, GET_CUR, CT_FOCUS_ABSOLUTE_CONTROL, &v, 2) != kIOReturnSuccess) return false;
    value = USBToHostWord(v);
    return true;
}

bool UVCCameraControl::setFocus(int value) {
    if (!isOpen() || !bFocusSupported) return false;
    value = std::max(mFocusMin, std::min(mFocusMax, value));
    value = mFocusMin + (int)std::lround((value - mFocusMin) / (double)mFocusStep) * mFocusStep;
    value = std::min(mFocusMax, value);
    uint16_t v = HostToUSBWord((uint16_t)value);
    IOReturn r = impl->request(REQ_TYPE_SET, SET_CUR, CT_FOCUS_ABSOLUTE_CONTROL, &v, 2);
    if (r != kIOReturnSuccess) {
        ofLogWarning("UVCCameraControl") << "setFocus failed: 0x" << std::hex << r;
    }
    return r == kIOReturnSuccess;
}
