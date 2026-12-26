#import <Cocoa/Cocoa.h>
#import <AVFoundation/AVFoundation.h>
#import <QuartzCore/QuartzCore.h>
#import <CoreVideo/CoreVideo.h>

// Called only after a user has explicitly enabled microphone forwarding
// and the paired Mac has confirmed the virtual input is available.
int iss_microphone_permission(int prompt) {
    @autoreleasepool {
        AVAuthorizationStatus status = [AVCaptureDevice authorizationStatusForMediaType:AVMediaTypeAudio];
        if (status == AVAuthorizationStatusAuthorized) return 1;
        if (status != AVAuthorizationStatusNotDetermined) return -1;
        if (prompt) {
            [AVCaptureDevice requestAccessForMediaType:AVMediaTypeAudio
                                   completionHandler:^(BOOL granted) {}];
        }
        return 0;
    }
}

// A display-only child leaves all hit testing and keyboard focus with GLFW.
@interface ISSFrameView : NSView
@property(nonatomic, strong) AVSampleBufferDisplayLayer *video;
@property(nonatomic) int64_t serial;
@end
@implementation ISSFrameView
- (NSView *)hitTest:(NSPoint)p { return nil; }
- (BOOL)acceptsFirstResponder { return NO; }
- (void)viewDidChangeBackingProperties {
    [super viewDidChangeBackingProperties];
    if (self.window) self.video.contentsScale = self.window.backingScaleFactor;
}
@end

void *iss_open(void *window) {
    @autoreleasepool {
        if (!window || !NSThread.isMainThread) return NULL;
        NSWindow *win = (__bridge NSWindow *)window;
        NSView *root = win.contentView;
        if (!root) return NULL;
        ISSFrameView *v = [[ISSFrameView alloc] initWithFrame:root.bounds];
        v.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
        v.video = [AVSampleBufferDisplayLayer layer];
        v.video.contentsScale = win.backingScaleFactor;
        // Same full-canvas, per-axis mapping as Renderer and to_canvas.
        v.video.videoGravity = AVLayerVideoGravityResize;
        v.layer = v.video;
        v.wantsLayer = YES;
        [root addSubview:v positioned:NSWindowAbove relativeTo:nil];
        return (__bridge_retained void *)v;
    }
}

int iss_show(void *handle, void *image) {
    @autoreleasepool {
        if (!handle || !image || !NSThread.isMainThread) return -1;
        ISSFrameView *v = (__bridge ISSFrameView *)handle;
        CVPixelBufferRef pix = (CVPixelBufferRef)image;
        if (CVPixelBufferGetPixelFormatType(pix) != kCVPixelFormatType_420YpCbCr8BiPlanarFullRange) return -2;
        AVSampleBufferVideoRenderer *r = v.video.sampleBufferRenderer;
        if (r.status == AVQueuedSampleBufferRenderingStatusFailed) return -3;
        CMVideoFormatDescriptionRef fmt = NULL;
        if (CMVideoFormatDescriptionCreateForImageBuffer(NULL, pix, &fmt)) return -4;
        CMSampleTimingInfo t = {kCMTimeInvalid,CMTimeMake(++v.serial, 600),kCMTimeInvalid};
        CMSampleBufferRef sample = NULL;
        OSStatus err = CMSampleBufferCreateReadyWithImageBuffer(NULL, pix, fmt, &t, &sample);
        CFRelease(fmt);
        if (err) return -5;
        CFArrayRef items = CMSampleBufferGetSampleAttachmentsArray(sample, true);
        if (!items || !CFArrayGetCount(items)) { CFRelease(sample); return -6; }
        CFMutableDictionaryRef a = (CFMutableDictionaryRef)CFArrayGetValueAtIndex(items,0);
        CFDictionarySetValue(a,kCMSampleAttachmentKey_DisplayImmediately,kCFBooleanTrue);
        // The sample owns its CVPixelBuffer after returning to Python.
        BOOL flush = r.requiresFlushToResumeDecoding || !r.readyForMoreMediaData;
        if (flush) [r flush];
        [r enqueueSampleBuffer:sample];
        CFRelease(sample);
        return (v.video.readyForDisplay ? 1 : 0) | (flush ? 2 : 0);
    }
}

void iss_close(void *handle) {
    @autoreleasepool {
        if (!handle) return;
        ISSFrameView *v = CFBridgingRelease(handle);
        [v.video.sampleBufferRenderer flush];
        [v removeFromSuperview];
    }
}
