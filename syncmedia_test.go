package main

import (
	"context"
	"crypto/sha256"
	"encoding/hex"
	"io"
	"os"
	"path/filepath"
	"testing"

	"github.com/aws/aws-sdk-go-v2/aws"
	"github.com/aws/aws-sdk-go-v2/service/s3"
	"github.com/aws/smithy-go"
	"github.com/stretchr/testify/require"
	"golang.org/x/xerrors"
)

type fakeMediaStore struct {
	head    *s3.HeadObjectOutput
	headErr error
	putErr  error
	puts    []*s3.PutObjectInput
	body    []byte
}

func (s *fakeMediaStore) HeadObject(context.Context, *s3.HeadObjectInput, ...func(*s3.Options)) (*s3.HeadObjectOutput, error) {
	return s.head, s.headErr
}

func (s *fakeMediaStore) PutObject(_ context.Context, input *s3.PutObjectInput, _ ...func(*s3.Options)) (*s3.PutObjectOutput, error) {
	s.puts = append(s.puts, input)
	body, err := io.ReadAll(input.Body)
	if err != nil {
		return nil, xerrors.Errorf("reading upload body: %w", err)
	}
	s.body = body
	return &s3.PutObjectOutput{}, s.putErr
}

func TestUploadMedia(t *testing.T) {
	data := []byte("%PDF-test")
	hash := sha256.Sum256(data)
	checksum := hex.EncodeToString(hash[:])
	path := filepath.Join(t.TempDir(), "document.pdf")
	require.NoError(t, os.WriteFile(path, data, 0o600))

	for _, tt := range []struct {
		name     string
		head     *s3.HeadObjectOutput
		headErr  error
		putErr   error
		dryRun   bool
		uploaded bool
		wantErr  string
		wantPuts int
	}{
		{
			name: "unchanged",
			head: &s3.HeadObjectOutput{
				Metadata:     map[string]string{"sha256": checksum},
				ContentType:  aws.String("application/pdf"),
				CacheControl: aws.String(mediaCacheControl),
			},
		},
		{
			name:     "new object",
			headErr:  &smithy.GenericAPIError{Code: "NotFound", Message: "missing"},
			uploaded: true,
			wantPuts: 1,
		},
		{
			name:     "changed content",
			head:     &s3.HeadObjectOutput{Metadata: map[string]string{"sha256": "old"}},
			uploaded: true,
			wantPuts: 1,
		},
		{
			name: "refresh headers",
			head: &s3.HeadObjectOutput{
				Metadata: map[string]string{"sha256": checksum},
			},
			uploaded: true,
			wantPuts: 1,
		},
		{
			name:     "dry run never uploads",
			headErr:  &smithy.GenericAPIError{Code: "NoSuchKey", Message: "missing"},
			dryRun:   true,
			uploaded: true,
		},
		{
			name:    "access denied is not missing",
			headErr: &smithy.GenericAPIError{Code: "AccessDenied", Message: "denied"},
			wantErr: "AccessDenied",
		},
		{
			name:    "network error",
			headErr: xerrors.New("connection failed"),
			wantErr: "connection failed",
		},
		{
			name:     "upload failure",
			headErr:  &smithy.GenericAPIError{Code: "NotFound", Message: "missing"},
			putErr:   xerrors.New("upload failed"),
			wantErr:  "upload failed",
			wantPuts: 1,
		},
	} {
		t.Run(tt.name, func(t *testing.T) {
			store := &fakeMediaStore{head: tt.head, headErr: tt.headErr, putErr: tt.putErr}
			m := &localMediaFile{SourcePath: path, ObjectKey: "content/pages/test/document.pdf"}
			uploaded, err := uploadOne(t.Context(), getLog(), store, m, &syncMediaFlags{
				bucket: "media-bucket", dryRun: tt.dryRun,
			})
			if tt.wantErr != "" {
				require.ErrorContains(t, err, tt.wantErr)
			} else {
				require.NoError(t, err)
			}
			require.Equal(t, tt.uploaded, uploaded)
			require.Len(t, store.puts, tt.wantPuts)
			if tt.wantPuts > 0 {
				input := store.puts[0]
				require.Equal(t, "media-bucket", aws.ToString(input.Bucket))
				require.Equal(t, m.ObjectKey, aws.ToString(input.Key))
				require.Equal(t, "application/pdf", aws.ToString(input.ContentType))
				require.Equal(t, mediaCacheControl, aws.ToString(input.CacheControl))
				require.Equal(t, checksum, input.Metadata["sha256"])
				require.Equal(t, data, store.body)
			}
		})
	}
}

func TestSyncMediaRejectsInvalidConfiguration(t *testing.T) {
	for _, tt := range []struct {
		name  string
		flags syncMediaFlags
		err   string
	}{
		{"missing bucket", syncMediaFlags{}, "bucket is required"},
		{"zero concurrency", syncMediaFlags{bucket: "media", debounceMs: 750}, "concurrency"},
		{"negative debounce", syncMediaFlags{bucket: "media", concurrency: 8, debounceMs: -1}, "debounce"},
	} {
		t.Run(tt.name, func(t *testing.T) {
			require.ErrorContains(t, runSyncMedia(t.Context(), &tt.flags), tt.err)
		})
	}
}
